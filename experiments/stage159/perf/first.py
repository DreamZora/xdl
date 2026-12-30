"""Check the anomalous first hub request with more pairs and scheduler readings."""
import argparse
import csv
from math import ceil
import os
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage141events.__main__ import require
from experiments.stage87counter.__main__ import child
from .__main__ import ORDERS, fixtures, once, requests, summary, v1


def measure(root, exe):
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) == 2, "select two cores using taskset")
    for arm in "abr":
        copy(exe, root / arm)
    case, reports = next((c, r) for c, r in fixtures(root, exe) if c.task == "hub")
    args, data = requests(case, reports)["base"]
    for window, cpu in enumerate(cpus):
        os.sched_setaffinity(0, {cpu})
        for i in range(101):
            ns = dict(cpu=cpu, trial=i+1, a=0, b=0, r=0)
            for arm in ORDERS[(i+window) % len(ORDERS)]:
                if arm == "b":
                    start = perf_counter_ns()
                    with child(case.work, root/arm, 0) as proc:
                        ns["launch"] = perf_counter_ns()-start
                        stats = v1(proc, data, reports["base"])
                        ns.update(b=stats["wall"], work=stats["cpu"], wait=stats["wait"])
                else:
                    ns[arm] = once(root/arm, case.work, args, reports["base"])
            yield ns


def report(samples):
    for cpu in sorted({r["cpu"] for r in samples}):
        rows = [r for r in samples if r["cpu"] == cpu]
        require(len(rows) == 101, cpu)
        print(cpu, "P50/P95 ms", {k:summary([int(r[k]) for r in rows])
                                for k in ("a", "b", "r", "work", "wait")})
        ordered = sorted(rows, key=lambda r:int(r["b"]))
        print("V1 at P95 and max (ns)", ordered[ceil(.95*len(rows))-1], ordered[-1])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--run", type=Path)
    args = p.parse_args()
    if args.run:
        with TemporaryDirectory() as tmp:
            series = list(measure(Path(tmp), args.run.resolve(strict=True)))
        with args.out.open("x") as stream:
            w = csv.DictWriter(stream, list(series[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(series)
    with args.out.open() as stream:
        report(list(csv.DictReader(stream)))
