"""Migrate the pre-registered rotating cache and audit its masks and both clocks."""
import argparse
from dataclasses import replace as with_changes
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage78lang.replay import bench, call, compare, require, word
from experiments.stage92.delay import Case, replace
from experiments.stage92.delay.__main__ import interpreted

from .hardware import collision, hardware
from .oracle import ports, vectors

HERE = Path(__file__).resolve().parent


def inspect(work, case, fmt, top):
    """Observe the existing cell enables before each write edge and stored bits after it."""
    width = case.outputs["q"]
    cells = {c["connections"]["Q"][0]: c for c in top["cells"].values() if "DFF" in c["type"]}
    outputs = [b for pin in case.outputs for b in top["ports"][pin]["bits"]]
    for bit in outputs:
        ff = cells[bit]
        require(ff["type"].startswith("$_SDFFE_NN0") and
                ff["connections"]["C"] == top["ports"]["play_clk"]["bits"], (fmt, bit, ff))
    bank = "cells" if fmt == "hand" else "entries"
    stored, enables = [], []
    for i in range(8):
        name = f"xumi$entries${i}" if fmt == "gates" else f"{bank}[{i}]"
        for bit in top["netnames"][name]["bits"]:
            ff = cells[bit]
            require(ff["type"] == "$_DFFE_PP_" and
                    ff["connections"]["C"] == top["ports"]["edit_clk"]["bits"], (fmt, bit, ff))
            stored.append(bit)
            enables.append(ff["connections"]["E"][0])
    require(len(stored) == len(set(stored)) == 8 * width and
            set(cells) == set(outputs + stored), (fmt, cells))
    # The probed netlist has additional outputs. Keep the original for the I/O replay.
    top["ports"]["contents"] = dict(direction="output", bits=stored)
    top["ports"]["selected"] = dict(direction="output", bits=enables)
    data = dict(modules={case.top: top})
    (work/"probe.json").write_text(json.dumps(data))
    call(work, "yosys", "-qp", "read_json probe.json; check -assert; write_verilog -noattr probe.v")
    probes = dict(contents=len(stored), selected=len(enables))
    (work/"probe_tb.v").write_text(bench(case.inputs, probes, case.top, len(case.rows)))
    call(work, "iverilog", "-g2001", "-s", "bench", "-o", "probe", "probe.v", "probe_tb.v")
    trace = call(work, "vvp", "probe").splitlines()
    state = ["x"] * len(stored)
    clock, selected, writes = 0, None, 0
    for i, ((pins, _), line) in enumerate(zip(case.rows, trace, strict=True), 1):
        if pins["edit_clk"] and not clock:
            base = pins["slot"] * width
            mask = pins["mask"] if pins["save"] and not pins["edit_reset"] else 0
            require(selected == word(mask << base, len(stored)), (fmt, i, pins, selected))
            writes += int(bool(mask))
            for j in range(width):
                if mask >> j & 1:
                    state[base+j] = str(pins["mark"] >> j & 1)
        clock = pins["edit_clk"]
        contents, selected = line.split()
        require(contents == "".join(reversed(state)), (fmt, i, pins, contents))
    require(writes == case.counts["writes"], (fmt, writes))


def contracts(work, exe, case, static):
    """Use an empty root for the approved contract, fault diagnostics and restored trace."""
    width = case.outputs["q"]
    intent = json.loads((HERE/"ports.json").read_text())
    bank, = intent["banks"]
    if width != 9:
        bank["width"] = bank["write"]["mask_bits"] = width
        bank["word"]["type"] = f"uint[{width}]"
    (work/"ports.json").write_text(json.dumps(intent))
    path = work/"score.xum"
    path.write_text(case.source)
    args = ["memory", path.name, "-P", f"W={width}", "--check", "ports.json"]
    run = isolated_run(work, exe, runtime=() if static else RUNTIME)
    expected = dict(format="xumi-memory-check-v1", scope="logical", top="score", status="matched",
                    checked=1, differences=[], missing=[], uncovered=[])
    require(json.loads(run(*args)) == expected, width)
    for old, new, error in [
        ("read_disjoint", "read_old", ":18:31: E_CDC: entries belongs to edit, accessed from play"),
        ("save, mask)", "fetch, mask)", ":14:35: E_CDC: fetch belongs to play, accessed from edit"),
    ]:
        path.write_text(replace(case.source, old, new))
        run(*args, error=error)
    path.write_text(replace(case.source, "falling(play_clk)", "rising(play_clk)"))
    changed = json.loads(run(*args, status=2))
    diff, = changed["differences"]
    require(changed["status"] == "mismatch" and diff["path"] == "score.entries" and
            diff["field"] == "read" and diff["line"] == 18 and
            diff["expected"]["control"]["edge"] == "Falling" and
            diff["actual"]["control"]["edge"] == "Rising", changed)
    path.write_text(case.source)
    require(json.loads(run(*args)) == expected, "contract did not recover")
    data = "".join(json.dumps(dict(inputs=p)) + "\n" for p, _ in case.rows).encode()
    result = run(path.name, "-P", f"W={width}", "--events", "-", "--known-bits", data=data)
    return path, result


def mutations(work, cmd, case, hand):
    """Cut before potential later collisions caused by changing the address path."""
    width = case.outputs["q"]
    partial = "x" * (width - 3) + "0x1"
    faults = {}
    for name, xumi_edit, sv_edit, event, pin, expected, observed in [
        ("edge", ("falling(play_clk)", "rising(play_clk)"), ("negedge", "posedge"),
         3, "head", "000", "xxx"),
        ("offset", ("cursor +% offset", "cursor"), ("head + offset", "head"),
         9, "q", partial, "x" * width),
        ("hold", ("fetch ? cursor +% stride : cursor", "cursor +% stride"),
         ("head <= head + stride;\n        end", "head <= head + stride;\n        end else head <= head + stride;"),
         31, "head", "110", "011"),
        ("mask", ("save, mask)", "save, mask ^ ((mask & 0) -% 1))"), ("if (mask[k])", "if (!mask[k])"),
         9, "q", partial, "0" * (width-3) + "x0x"),
    ]:
        path = work/"fault.xum"
        path.write_text(replace(case.source, *xumi_edit))
        rows = case.rows[:event]
        if name == "edge":
            # SV sees X->1 on the first drive; Xumi establishes a clock baseline.
            # Give that edge nothing to sample so both check the real falling edge.
            initial, state = rows[0]
            rows[0] = (dict(initial, play_n=1, fetch=0), state)
        if name == "mask":
            # Disarm the zero-mask write, which is no longer a no-op when inverted.
            rows = [(dict(p, save=0) if i in (4, 5) else p, e) for i, (p, e) in enumerate(rows, 1)]
        trial = with_changes(case, name=name, source=path.read_text(), rows=rows)
        bad_cmd = [cmd[0], path.name, *cmd[2:]]
        fault = compare(rows, interpreted(work, bad_cmd, trial))
        item = fault[pin]
        require((item["first"], item["expected"], item["observed"]) == (event, expected, observed),
                (name, fault))
        hardware(work, bad_cmd, trial, replace(hand, *sv_edit), fault)
        faults[name] = fault
    return faults


def exercise(exe, width, static):
    rows, index, counts = vectors(width)
    case = Case(f"score-{width}", "score", (HERE/"score.xum").read_text(),
                *ports(width), dict(W=width), rows, counts)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path, isolated = contracts(work, exe, case, static)
        cmd = [exe, path.name, "-P", f"W={width}"]
        collision(work, cmd, case, "entries", index + 1, "mask", 0)
        hand = replace((HERE/"reference.sv").read_text(), "W=9", f"W={width}")
        faults = mutations(work, cmd, case, hand)
        diff = compare(rows, interpreted(work, cmd, case))
        require(not diff, (case.name, diff))
        recovered = call(work, *cmd, "--events", "events.jsonl", "--known-bits")
        require(isolated == recovered.encode(), "isolated trace differs")
        costs = hardware(work, cmd, case, hand, {}, inspect)
        return dict(events=len(rows), counts=counts, costs=costs, collision_event=index+1, faults=faults)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static", action="store_true")
    options = parser.parse_args()
    exe = options.compiler.resolve(strict=True)
    print(json.dumps({w: exercise(exe, w, options.static) for w in (9, 13)}, indent=2, sort_keys=True))
