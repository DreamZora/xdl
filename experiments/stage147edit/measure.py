"""Compare ordinary V1 and opt-in edit_history with the same application and binary."""
import argparse
import csv
from itertools import permutations
from math import ceil
import os
from pathlib import Path
from shutil import copy
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import json

from experiments.stage87counter.__main__ import child, exchange
from experiments.stage111.__main__ import peak
from experiments.stage141events.__main__ import require
from experiments.stage141hold.__main__ import compare, encode, trace
from .__main__ import HERE, frames


def check(response, rows, tracked, expected):
    result = json.loads(response)
    require(result["ok"] and result["plan_reused"] == expected, result.get("diagnostic", expected))
    require(("edit" in result) == tracked, "wrong response mode")
    compare(result["trace"], rows)
    if tracked and expected and rows[-1]["engine"] == "orc":
        require(result["edit"]["inputs"] == "packed", result["edit"])


def measure(root, exe, cpus):
    programs = "abr"
    for name in programs:
        copy(exe, root / name)
    for path in ("sample.xum", "lookup.xum", "register.xum", "code.hex"):
        copy(HERE / path, root / path)
    data = {width: list(frames(width)) for width in (8, 129)}
    for width, records in data.items():
        (root/f"rows{width}").write_text(encode(records))
    orders = list(permutations(programs))
    for window, cpu in enumerate(cpus):
        os.sched_setaffinity(0, {cpu})
        for engine in (("orc", "interpreter") if not window else ("interpreter", "orc")):
            expected = {w: trace(records, "sim", engine) for w, records in data.items()}
            req = dict(version=1, top="sample.xum", libs=["lookup.xum", "register.xum"],
                       images={"CODE": "code.hex"}, engine=engine)
            jobs = {}
            for arm in programs:
                for w in data:
                    extra = dict(edit_history=True) if arm == "b" else {}
                    jobs[arm, w] = encode([dict(req, **extra, params=dict(W=w), sim=f"rows{w}")]).encode()
            for i in range(12):
                for arm in orders[i % 6]:
                    binary = root/arm
                    start = perf_counter_ns()
                    cold = subprocess.run([binary, "--session-v1"], input=jobs[arm, 8], cwd=root,
                                          capture_output=True, check=True, timeout=60)
                    cold_ns = perf_counter_ns()-start
                    check(cold.stdout, expected[8], arm == "b", False)
                    with child(root, binary, 0) as proc:
                        phases = [("first", 8, False), ("repeat", 8, True), ("different", 129, False)]
                        for name, w, hit in phases:
                            raw, stats = exchange(proc, jobs[arm, w], False)
                            check(raw, expected[w], arm == "b", hit)
                            yield dict(cpu=cpu, engine=engine, arm=arm, trial=i+1,
                                       phase=name, wall=stats["wall"], peak_kib=peak(proc),
                                       cold=cold_ns if name=="first" else "")
            # All three processes stay alive throughout the edit sequence.
            with child(root, root/"a", 0) as a, child(root, root/"b", 0) as b, child(root, root/"r", 0) as r:
                live = dict(a=a, b=b, r=r)
                for w in (8,129):
                    for arm, proc in live.items():
                        raw, _ = exchange(proc, jobs[arm, w], False)
                        check(raw, expected[w], arm == "b", False)
                for i in range(101):
                    for phase, w in (("undo", 8),("redo", 129)):
                        for arm in orders[(i + window) % 6]:
                            proc = live[arm]
                            raw, stats = exchange(proc, jobs[arm, w], False)
                            check(raw, expected[w], arm == "b", arm == "b")
                            yield dict(cpu=cpu, engine=engine, arm=arm, trial=i+1, phase=phase,
                                       wall=stats["wall"], peak_kib=peak(proc), cold="")


def report(data):
    for cpu in sorted({row["cpu"] for row in data}):
        for engine in ("interpreter", "orc"):
            for phase in ("first", "repeat", "different", "undo", "redo"):
                groups = [[row for row in data if (row["cpu"], row["engine"], row["phase"], row["arm"])
                           == (cpu, engine, phase, arm)] for arm in "abr"]
                count = 101 if phase in ("undo", "redo") else 12
                require(all(len(g)==count for g in groups), phase)
                for metric in ("wall","cold") if phase=="first" else ("wall",):
                    values = [[int(row[metric]) / 1e6 for row in group] for group in groups]
                    summary = [(median(v),sorted(v)[ceil(len(v)*0.95)-1]) for v in values]
                    ratios = [(v/(u*w)**0.5, w/u) for u,v,w in zip(*values)]
                    print(cpu,engine,phase,metric,
                          *(f"{m:.4f}/{p:.4f}" for m,p in summary),
                          *(f"{(median(r)-1)*100:+.2f}%" for r in zip(*ratios)),
                          *(int(median(int(row['peak_kib']) for row in g)) for g in groups))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--run", type=Path)
    args = parser.parse_args()
    if args.run:
        cpus = sorted(os.sched_getaffinity(0))
        require(len(cpus)==2, "select two separate cores using taskset")
        with TemporaryDirectory() as tmp:
            rows = list(measure(Path(tmp), args.run.resolve(strict=True), cpus))
        with args.results.open("x") as f:
            writer = csv.DictWriter(f, list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    with args.results.open() as f:
        report(list(csv.DictReader(f)))
