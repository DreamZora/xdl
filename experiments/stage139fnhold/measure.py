"""Pair one-shot and resident V1 edits under the same native release binary."""
import argparse
from contextlib import ExitStack
import csv
import json
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage5.runner import edit
from experiments.stage74edits import FORMAL, wire
from experiments.stage74edits.measure import finish, launch, memory, timeout
from experiments.stage78lang import require
from experiments.stage86edits.measure import exchange
from experiments.stage107.__main__ import expected, write_rows
from .oracle import FAULTS, selector

HERE = Path(__file__).resolve().parent
LANES = ("original", "generic")
MODES = ("fresh", "resident")


def cases(root, arm):
    text = (HERE / arm / "selector.xdl").read_text()
    wide = edit(text, "pos = 4", "pos = 65")
    for name, source, width in [
        ("initial", text, 4), ("width", wide, 65),
        ("error", edit(wide, *FAULTS["same_width"]), 65), ("repair", wide, 65), ("restore", text, 4),
    ]:
        rows = selector(width)[2][:4]
        vector = f"{width}.jsonl"
        write_rows(root, rows, vector)
        payload = wire(dict(version=1, top="selector.xdl", sim=vector, emit=[]))
        yield name, (source, payload, expected(rows))


def check(proc, case, is_error):
    source, payload, trace = case
    raw = exchange(proc, payload)
    reply = json.loads(raw)
    if is_error:
        diag = reply["diagnostic"]
        at = diag["primary"]
        token = source.splitlines()[at["line"]-1][at["column"]-1:at["end_column"]-1]
        require(not reply["ok"] and diag["code"] == "E_TYPE" and token == "spare", diag)
    else:
        require(reply["ok"] and reply["trace"] == trace, reply.get("diagnostic"))
    return int(bool(reply.get("plan_reused")))


def run(exe, root, writer):
    inputs, folders, running = {}, {}, {}
    with ExitStack() as stack:
        for arm in LANES:
            for mode in MODES:
                work = folders[arm, mode] = root / arm / mode
                work.mkdir(parents=True)
                inputs[arm, mode] = dict(cases(work, arm))
        for i in range(FORMAL + 1):
            operations = ("width", "error", "repair", "restore") if i else ("initial",)
            for j, step in enumerate(operations):
                for mode in (MODES if (i+j) % 2 else MODES[::-1]):
                    for arm in (LANES if (i+j) % 2 else LANES[::-1]):
                        key = arm, mode
                        work, case = folders[key], inputs[key][step]
                        create = not i or mode == "fresh"
                        start = perf_counter_ns()
                        (work / "selector.xdl").write_text(case[0])
                        if create:
                            ready = perf_counter_ns()
                            proc = launch(exe, work)
                            spawn = perf_counter_ns() - ready
                            if mode == "resident":
                                running[key] = stack.enter_context(proc)
                        else:
                            proc, spawn = running[key], 0
                        reused = check(proc, case, step == "error")
                        elapsed = perf_counter_ns() - start
                        peak = memory(proc)[1]
                        if mode == "fresh":
                            with proc:
                                finish(proc, step == "error")
                        writer.writerow((i, step, mode, arm, elapsed, spawn, peak, reused))
        for proc in running.values():
            finish(proc, True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    require(len(os.sched_getaffinity(0)) == 1, "pin a single available CPU with taskset")
    signal.signal(signal.SIGALRM, timeout)
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("round", "step", "mode", "arm", "checked_ns", "spawn_ns", "peak_kib", "plan_reused"))
    with TemporaryDirectory() as d:
        run(args.compiler.resolve(strict=True), Path(d), writer)


if __name__ == "__main__":
    main()
