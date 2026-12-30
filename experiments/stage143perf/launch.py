"""Diagnose short event replay by splitting output delivery and process cleanup."""
import argparse
import csv
import os
from itertools import permutations
from pathlib import Path
from resource import getrusage, RUSAGE_CHILDREN
from shutil import copy, copyfile
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage72 import require
from .__main__ import HERE, TOP, fixtures, ROUNDS


def sample(root, exe, job):
    args, expected = job
    before = getrusage(RUSAGE_CHILDREN)
    start = perf_counter_ns()
    with subprocess.Popen([exe, *args], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        launched = perf_counter_ns()
        data = p.stdout.read(len(expected))
        end = perf_counter_ns()
        extra, err = p.communicate(timeout=30)
        done = perf_counter_ns()
    after = getrusage(RUSAGE_CHILDREN)
    require(data == expected and not extra and not err and p.returncode == 0, (exe, err[:256]))
    return dict(launch=launched-start, delivery=end-start, cleanup=done-end, cli=done-start,
                user=round((after.ru_utime-before.ru_utime)*1e9),
                system=round((after.ru_stime-before.ru_stime)*1e9),
                faults=after.ru_minflt-before.ru_minflt, major=after.ru_majflt-before.ru_majflt)


def collect(root, old, new, cpus):
    copyfile(HERE / TOP, root / TOP)
    cases = fixtures(root, 64, "events")
    for name, src in (("a", old), ("b", new), ("r", old)):
        copy(src, root / name)
    orders = list(permutations("abr"))
    for cpu in cpus:
        os.sched_setaffinity(0, {cpu})
        for i in range(ROUNDS):
            variants = [("orc", "shared"), ("orc", "separate"),
                        ("interpreter", "shared"), ("interpreter", "separate")]
            for engine, mode in variants if i % 2 else reversed(variants):
                for pos, arm in enumerate(orders[i % len(orders)]):
                    name = "a" if mode == "shared" and arm == "r" else arm
                    times = sample(root, root / name, cases[engine, "cli"])
                    yield dict(cpu=cpu, engine=engine, mode=mode, arm=arm, round=i + 1, pos=pos, **times)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline", type=Path)
    p.add_argument("candidate", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) == 2, "pin to the same two CPUs as the original test")
    with TemporaryDirectory() as temp:
        rows = list(collect(Path(temp), args.baseline, args.candidate, cpus))
    with args.out.open("x") as fp:
        writer = csv.DictWriter(fp, rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    report(cpus, rows)


def report(cpus, rows):
    for cpu in cpus:
        for mode in ("shared", "separate"):
            for engine in ("orc", "interpreter"):
                group = [r for r in rows if (r["cpu"], r["mode"], r["engine"]) == (cpu, mode, engine)]
                arms = [[r for r in group if r["arm"] == a] for a in "abr"]
                print(cpu, mode, engine, "a/b/r")
                for key in ("cli", "delivery", "cleanup", "user", "system", "faults"):
                    scale = 1 if key == "faults" else 1e6
                    values = [median(r[key] for r in arm) / scale for arm in arms]
                    change = ""
                    if key in ("cli", "delivery", "cleanup"):
                        ratio = median(b[key] / (a[key] * r[key])**0.5
                                       for a, b, r in zip(*arms, strict=True))
                        change = f"{100 * (ratio - 1):+.2f}%"
                    print(key, *(f"{x:.4f}" for x in values), change)


if __name__ == "__main__":
    main()
