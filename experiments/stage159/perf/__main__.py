"""Matched one-shot/review measurements; the compiler does not run this script."""
import argparse
from contextlib import ExitStack
import csv
from itertools import permutations
import json
from math import ceil
import os
from pathlib import Path
from shutil import copy
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage74 import encoded
from experiments.stage87counter.__main__ import child, exchange
from experiments.stage111.__main__ import peak
from experiments.stage141events.__main__ import require
from .cases import fixtures

ORDERS = list(permutations("abr"))
STEPS = ("base", "edit", "alternate", "fault", "repair", "undo")


def requests(case, reports):
    """One line per request; the source snapshot is never inferred from the session."""
    jobs = {}
    for phase in STEPS:
        review = dict(plan="review.json", path=case.focus, limit=64)
        req = dict(case.design, review=review)
        if phase != "base":
            review["baseline"] = reports["base"]["snapshot"]
        if phase in case.changes:
            req["overlays"] = {str(case.work / p): text for p, text in case.changes[phase].items()}
        if phase == "repair":
            review["full"] = True
        jobs[phase] = case.cli(phase), encoded(req)
    return jobs


def v1(proc, line, expected):
    raw, stats = exchange(proc, line, False)
    reply = json.loads(raw)
    require(reply["version"] == 1 and reply["ok"] == (expected["review"]["status"] != "rejected"),
            reply.get("diagnostic", reply.get("ok")))
    reuse = reply["reuse"]
    warm = "baseline" in json.loads(line)["review"]
    require(reuse["compiler"] == warm and
            reuse["reason"] == ("same_snapshot" if warm else "first"), reuse)
    if warm:
        require(reuse["inputs"]["retained"] == reuse["inputs"]["read"], reuse)
    for key in ("compiler", "snapshot", "format"):
        require(reply[key] == expected[key], ("snapshot mismatch", key))
    if not reply["ok"]:
        require(reply["diagnostic"]["code"] == "E_REVIEW", reply["diagnostic"])
    # Rebuild counts can differ: cold applies the edit to the original, warm
    # to the previous successful revision. The checked definitions must agree.
    current, cold = reply["review"], expected["review"].copy()
    if "edit" in cold:
        old = cold.pop("edit")
        new = current.pop("edit")
        require(sorted(old["rebuilt"] + old["reused"]) == sorted(new["rebuilt"] + new["reused"]),
                (old, new))
    require(current == cold, [k for k in current.keys() | cold.keys() if current.get(k) != cold.get(k)])
    return stats


def once(exe, work, args, expected, rss=False):
    cmd = [exe, *args]
    if rss:
        cmd = ["/usr/bin/time", "-o", "rss", "-f", "%M", *cmd]
    t = perf_counter_ns()
    proc = subprocess.run(cmd, capture_output=True, cwd=work, timeout=60)
    ns = perf_counter_ns() - t
    require(proc.returncode == int(expected["review"]["status"] == "rejected") and not proc.stderr,
            (args, proc.stderr[:256], proc.stdout[:256]))
    require(json.loads(proc.stdout) == expected, ("CLI response differs", args))
    if rss:
        return int((work / "rss").read_text().splitlines()[-1])
    return ns


def collect(root, compiler, cpus):
    for arm in "abr":
        copy(compiler, root / arm)
    cases = list(fixtures(root, compiler))
    for window, cpu in enumerate(cpus):
        os.sched_setaffinity(0, {cpu})
        for case, reports in cases if not window else reversed(cases):
            print(cpu, case.task, "load", os.getloadavg(), flush=True)
            jobs = requests(case, reports)

            def measure(stack, trial, step, phase):
                nonlocal proc
                args, data = jobs[phase]
                expected = reports[phase]
                ns = {}
                launch = 0
                for arm in ORDERS[(window + trial - 1) % len(ORDERS)]:
                    if arm == "b":
                        if proc is None:
                            start = perf_counter_ns()
                            proc = stack.enter_context(child(case.work, root/"b", 1))
                            launch = perf_counter_ns() - start
                        ns["b"] = v1(proc, data, expected)["wall"]
                        rss = peak(proc)
                    else:
                        ns[arm] = once(root / arm, case.work, args, expected)
                row = dict(cpu=cpu, task=case.task, trial=trial, step=step, phase=phase,
                           a=ns["a"], b=ns["b"], r=ns["r"], launch=launch, peak_b=rss)
                # Take separate GNU time samples outside each latency measurement.
                for arm in ("a", "r"):
                    row["peak_" + arm] = (once(root / arm, case.work, args, expected, rss=True)
                                          if trial <= 3 else "")
                return row

            for i in range(1, 13):
                with ExitStack() as stack:
                    proc = None
                    for phase in STEPS:
                        yield measure(stack, i, phase, phase)
            with ExitStack() as stack:
                proc = stack.enter_context(child(case.work, root/"b", 0))
                for phase in ("base", "alternate"):
                    v1(proc, jobs[phase][1], reports[phase])
                for i in range(1, 102):
                    yield measure(stack, i, "hot", "edit" if i % 2 else "alternate")


def summary(ns):
    return f"{median(ns)/1e6:.3f}/{sorted(ns)[ceil(.95*len(ns))-1]/1e6:.3f}"


def report(data):
    cores = sorted({int(r["cpu"]) for r in data})
    require(len(cores) == 2 and len(data) == 6 * (101 + 12 * len(STEPS)), "incomplete samples")
    print("cpu task step CLI / V1 / CLI repeat / geometric CLI (ms P50/P95); paired %, noise %, peak KiB A/B/R")
    for cpu in cores:
        for task in ("press", "hub", "control"):
            for step in (*STEPS, "hot"):
                g = [r for r in data if (int(r["cpu"]), r["task"], r["step"]) == (cpu, task, step)]
                n = 101 if step == "hot" else 12
                require([int(r["trial"]) for r in g] == list(range(1, n+1)), (cpu, task, step))
                if step == "base":
                    print(cpu, task, "V1 launch", summary([int(r["launch"]) for r in g]))
                times = [[int(r[arm]) for r in g] for arm in "abr"]
                pairs = list(zip(*times))
                ratio = median(b / (a*r)**.5 for a, b, r in pairs)
                noise = median(max(a/r, r/a) for a, _, r in pairs)
                peaks = [max(int(r["peak_" + arm]) for r in g if r["peak_" + arm]) for arm in "abr"]
                print(cpu, task, step, *map(summary, times), summary([(a*r)**.5 for a, _, r in pairs]),
                      f"{100*(ratio-1):+.2f}",
                      f"{100*(noise-1):.2f}", *peaks)
                if step == "hot":
                    a, b, r = map(median, times)
                    print("faster than both, outside noise:", b < min(a, r) and ratio < 1/noise)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--run", type=Path)
    args = parser.parse_args()
    if args.run:
        cpus = sorted(os.sched_getaffinity(0))
        require(len(cpus) == 2, "select two free physical cores using taskset")
        with TemporaryDirectory() as tmp:
            samples = list(collect(Path(tmp), args.run.resolve(strict=True), cpus))
        with args.out.open("x") as stream:
            writer = csv.DictWriter(stream, list(samples[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(samples)
    with args.out.open() as stream:
        report(list(csv.DictReader(stream)))
