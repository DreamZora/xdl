"""Time the end-to-end loom preview with alternating V1 callers on Linux."""
import argparse
from contextlib import ExitStack
from itertools import permutations
import json
import os
from pathlib import Path
from platform import platform
import select
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage78lang import require
from experiments.stage92.integration.measure import session
from . import HERE, LIB, ROOT, observations
from .oracle import loom

LABELS = ("direct", "repeat_base", "reuse")
ORDERS = tuple(permutations(LABELS))
PHASES = ("fresh", "repeat", "edit", "full")
COUNT = 101
CHILD = "std$bits$$select_range$W$23$N$5$K$6"


def packet(label, edit, vectors):
    path = HERE / ("reuse" if label == "reuse" else "direct") / "loom.xum"
    body = path.read_text() + f"// edit {edit:03d}\n"
    job = dict(version=1, top=str(path), overlays={str(path): body}, sim=vectors, emit=[])
    if label == "reuse":
        job["library_roots"] = [str(LIB)]
    return (json.dumps(job) + "\n").encode()


def request(proc, start, data, label, phase, trace):
    proc.stdin.write(data)
    proc.stdin.flush()
    if not select.select([proc.stdout], [], [], 20)[0]:
        raise TimeoutError((label, phase))
    answer = json.loads(proc.stdout.readline())
    require(answer["ok"] and answer["trace"] == trace, (label, phase))
    plan = phase in ("repeat", "full")
    rebuilt, reused = ([], ["loom"]) if plan else (["loom"], [])
    if label == "reuse":
        (rebuilt if phase == "fresh" else reused).append(CHILD)
    require(answer["plan_reused"] == plan and sorted(answer["rebuilt"]) == rebuilt
            and sorted(answer["reused"]) == reused, (label, phase, answer["rebuilt"]))
    notices = [entry["code"] for entry in answer.get("notices", [])]
    require(notices == ["N_UNVERIFIED_PARAMS"] * (label == "reuse"), notices)
    return perf_counter_ns() - start


def run(work, compiler):
    rows = list(loom())
    expected = {}
    for key, vectors in [("short", rows[:8]), ("full", rows)]:
        (work / key).write_text("".join(json.dumps(row) + "\n" for row in vectors))
        expected[key] = observations(vectors)
    peak = {}
    samples = {phase: {label: [] for label in LABELS} for phase in PHASES}
    load = os.getloadavg()[0]
    with ExitStack() as stack:
        warm = {k: stack.enter_context(session(work, compiler, faults=False)) for k in LABELS}
        for k in LABELS:
            data = packet(k, 0, "short")
            request(warm[k], perf_counter_ns(), data, k, "fresh", expected["short"])
        for i in range(COUNT):
            for j, phase in enumerate(PHASES):
                for k in ORDERS[(i + j) % len(ORDERS)]:
                    key = "full" if phase == "full" else "short"
                    data = packet(k, i + int(phase in ("edit", "full")), key)
                    start = perf_counter_ns()
                    if phase == "fresh":
                        with session(work, compiler, faults=False) as proc:
                            ns = request(proc, start, data, k, phase, expected[key])
                    else:
                        ns = request(warm[k], start, data, k, phase, expected[key])
                    samples[phase][k].append(ns)
        for k, proc in warm.items():
            fields = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
            peak[k] = int(next(line for line in fields if line.startswith("VmHWM:")).split()[1])
    return dict(platform=platform(), cpu=sorted(os.sched_getaffinity(0)), peak_kib=peak,
                load=[load, os.getloadavg()[0]], samples_ns=samples)


def summary(report):
    print("CPU", report["cpu"], "load", report["load"], "KiB", report["peak_kib"])
    for phase in PHASES:
        measures = {}
        for k in LABELS:
            values = report["samples_ns"][phase][k]
            require(len(values) == COUNT and min(values) > 0, phase)
            measures[k] = [round(x / 1000, 2) for x in (
                median(values), sorted(values)[(95 * COUNT - 1) // 100])]
        print(phase, measures)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    cli.add_argument("--out", type=Path, help="collect a new 101-pair window")
    args = cli.parse_args()
    if args.out:
        with TemporaryDirectory() as tmp:
            record = run(Path(tmp), args.compiler.resolve(strict=True))
        args.out.write_text(json.dumps(record) + "\n")
        summary(record)
    else:
        for n in (1, 2):
            summary(json.loads((HERE / f"window{n}.json").read_bytes()))
