"""Trace each command independently of the two restartable local counters."""

import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage7a.runner import invoke, success
from experiments.stage8c import Design, bench
from experiments.stage8c.hardware import FILES, replay
from experiments.stage8c.oracle import Crossing
from experiments.stage8c.simulation import trace
from experiments.stage13.hardware import logic

HERE = Path(__file__).resolve().parent
LIB = HERE.parents[1] / "stage97/components/lib"
TOP = SimpleNamespace(
    top="dispatch_queue", name="dispatch_queue",
    inputs=dict(tx_clk=1, rx_clk=1, rst_n=1, issue=1, command=8,
                enable=1, restart_tx=1, restart_rx=1),
    outputs=dict(ready=1, sent=8, pending=1, next_code=8, commit=1, completed=8, applied=8),
)
FAULTS = {
    "admit_during_restart": ("valid_in = issue & !restart_tx", "valid_in = issue",
                             (25, "ready", 1, 0)),
    "pop_during_restart": ("ready_out = enable & !restart_rx", "ready_out = enable",
                           (40, "next_code", 22, 33)),
    "undo_command": ("next last_code = fire", "next last_code = restart_rx ? 0 : fire",
                     (40, "applied", 11, 0)),
}


def calendar():
    # Reuse the unbounded-ordinal model. Cohort ownership is independent of
    # both business counters and both resynchronized status flags.
    fifo = Crossing(Design("AsyncFifo", 8, 4))
    rows, accepted, applied, cancelled = [], [], [], []
    stats = Counter()
    sent = completed = last = 0

    def step(pins):
        nonlocal sent, completed, last
        tx = pins["tx_clk"] and not fifo.lines["clk_src"]
        rx = pins["rx_clk"] and fifo.lines["clk_dst"]
        write = pins["issue"] and not pins["restart_tx"]
        read = pins["enable"] and not pins["restart_rx"]
        before = fifo.outputs()
        if not pins["rst_n"]:
            cancelled.extend(fifo.queued)
            sent = completed = last = 0
        else:
            if tx and pins["restart_tx"]:
                sent = 0
                stats["tx_restarts"] += 1
            if rx and pins["restart_rx"]:
                completed = 0
                stats["rx_restarts"] += 1
            if tx and write and before["ready_in"]:
                accepted.append(pins["command"])
                sent += 1
            if rx and read and before["valid_out"]:
                last = before["data_out"]
                applied.append(last)
                completed += 1
        _, after = fifo.step(clk_src=pins["tx_clk"], clk_dst=1-pins["rx_clk"],
                             rst_n=pins["rst_n"], valid_in=write, data_in=pins["command"],
                             ready_out=read)
        rows.append((pins, dict(ready=after["ready_in"] & (1-pins["restart_tx"]),
                                sent=sent, pending=after["valid_out"], next_code=after["data_out"],
                                commit=after["valid_out"] & read, completed=completed, applied=last)))

    def cold():
        idle = dict.fromkeys(TOP.inputs, 0)
        step(idle)
        step(idle | dict(rst_n=1))
        for _ in range(4):
            tick(1, 1)

    def tick(tx, rx, code=0, enable=0, restart_tx=0, restart_rx=0):
        idle = dict(tx_clk=0, rx_clk=0, rst_n=1, issue=int(code != 0), command=code,
                    enable=enable, restart_tx=restart_tx, restart_rx=restart_rx)
        step(idle)
        step(idle | dict(tx_clk=tx, rx_clk=rx))
        step(idle)

    cold()
    tick(1, 0, 11)
    tick(1, 0, 22, restart_tx=1)
    for code in (22, 33, 44):
        tick(1, 0, code)
    require(list(fifo.queued) == [11, 22, 33, 44], "wrong contents after source restart")
    for _ in range(3):
        tick(1, 1, 55, 1)
    tick(0, 1, 55, 1, restart_rx=1)
    require(applied == [11] and last == 11 and completed == 0, "lost effect after sink restart")
    for _ in range(3):
        tick(0, 1, 55, 1)
    require(not fifo.queued and not fifo.outputs()["ready_in"], "credit reached stopped sender")
    for _ in range(3):
        tick(1, 0, 55)
    for code in (66, 77, 88):
        tick(1, 1, code, 1)
    cold()
    require(applied == [11, 22, 33, 44, 55] and cancelled == [66, 77, 88],
            "cold reset must cancel only uncommitted commands")

    # Hold the next code until accepted, even across a local restart.
    for a, b in ((2, 3), (5, 2)):
        goal = len(accepted) + 40
        for t in range(800):
            tx, rx = int(t % a == 0), int(t % b == 0)
            if not (tx or rx):
                continue
            code = 100 + len(accepted) if len(accepted) < goal else 0
            tick(tx, rx, code, int(t % 13 < 9), int(t % 17 == 2), int(t % 19 == 3))
            if len(accepted) == goal and not fifo.queued:
                break
        else:
            raise ValueError("failed to drain")
    require(applied == [code for code in accepted if code not in cancelled],
            "unaccounted or duplicate command")
    require(len(set(accepted)) == len(accepted), "non-unique command IDs")
    return rows, dict(events=len(rows), **stats, accepted=len(accepted), applied=len(applied),
                      cancelled=cancelled, simultaneous=fifo.totals["simultaneous"],
                      concurrent_transfer=fifo.totals["both_transfers"])


def exercise(work, cmd, rows, fault=None):
    vectors = work / "events.jsonl"
    vectors.write_text("".join(json.dumps(dict(inputs=i, expect=e)) + "\n" for i, e in rows))
    trace(invoke(work, cmd, "--events", vectors.name), TOP, rows, False, fault)
    bench.prepare(work, TOP, rows)
    costs = {}
    for fmt, output in FILES.items():
        success(invoke(work, cmd, "--emit", fmt, "-o", output))
        replay(work, TOP, rows, fmt, fault)
        if not fault:
            mapped = json.loads((work / "mapped.json").read_text())["modules"][TOP.top]
            costs[fmt] = logic(mapped)
    return costs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    rows, result = calendar()
    with TemporaryDirectory() as temp:
        work = Path(temp)
        source = work / "dispatch_queue.xum"
        cmd = [args.compiler.resolve(strict=True), source.name, "--library-root", LIB]
        original = (HERE / source.name).read_text()
        first = {}
        for key, (old, new, fault) in FAULTS.items():
            source.write_text(edit(original, old, new))
            exercise(work, cmd, rows[:fault[0]], fault)
            first[key] = fault
        source.write_text(original)
        result.update(first=first, cost=exercise(work, cmd, rows))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
