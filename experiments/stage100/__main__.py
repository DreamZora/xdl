"""Measure complete V1 requests and separately profile the checked interpreter."""
import argparse
import csv
import gzip
import json
import os
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory
from time import time_ns

from ..independent_replay.__main__ import copies
from ..stage72 import encode, require
from ..stage74 import order
from ..stage87counter.__main__ import child, exchange
from .workloads import CASES100, check

FIELDS = ("window", "round", "group", "case", "role", "step",
          "wall", "first", "tail", "cpu", "wait", "peak_kib")
GROUPS = ("control", "solo", "merged")
ROLES = ("base", "repeat", "test")
CPUS = (10, 12)


def schedule(rounds):
    for n in range(1, rounds + 1):
        for j in range(3):
            group = GROUPS[(n-1+j) % 3]
            for i in range(3):
                case = CASES100[(i+j+n-1) % 3]
                for role in order(i, n):
                    yield n, group, case, role


def record(proc, frames):
    for key, request, expected in frames:
        raw, timing = exchange(proc, request, False)
        require(raw == expected, f"reply changed for {key}: {raw[:200]!r}")
        status = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
        peak = next(int(s.split()[1]) for s in status if s.startswith("VmHWM:"))
        yield dict(step=key, peak_kib=peak, **timing)


def profiles(root, probe, count):
    (root / "case.json").write_text(json.dumps(dict(sources=["mac.xum"], params=dict(W=9, S=4, L=2))))
    samples = []
    for _ in range(count):
        row = json.loads(subprocess.check_output([probe, "case.json", "full"], cwd=root, timeout=20))
        require(row["samples"] == 4096 and not row["instrumented"], "unexpected kernel probe")
        samples.append(row)
    return samples


def collect(tools, out, formal):
    allowed = os.sched_getaffinity(0)
    if formal:
        require(set(CPUS) <= allowed and os.getloadavg()[0] < 12, "check affinity and background load")
    runs = 102 if formal else 2
    info = dict(rounds=runs, cpus=CPUS if formal else [10], controls={}, windows={},
                kernel=platform.release(), python=platform.python_version(),
                bytes={k: p.stat().st_size for k, p in tools.items()})
    out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory() as tmp, gzip.open(out / "samples.csv.gz", "wt", newline="") as file:
        root = Path(tmp)
        frames = {}
        for case in CASES100:
            (root / case).mkdir()
            frames[case], info["controls"][case] = check(root / case, tools, case)
        writer = csv.DictWriter(file, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        for window, cpu in enumerate(info["cpus"], 1):
            print("CPU", cpu, flush=True)
            os.sched_setaffinity(0, {cpu})
            copies_by_group = {}
            for group in GROUPS:
                folder = root / f"w{window}" / group.ljust(7, "0")
                folder.mkdir(parents=True)
                candidate = tools["base"] if group == "control" else tools[group]
                jobs = copies(folder, tools["base"], candidate, None)
                copies_by_group[group] = dict(base=jobs["base"], repeat=jobs["repeat"], test=jobs["fast"])
            loads = {}
            start = time_ns()
            for n, group, case, role in schedule(runs):
                if n not in loads:
                    loads[n] = os.getloadavg()[0]
                with child(root / case, copies_by_group[group][role], 1) as proc:
                    for row in record(proc, frames[case]):
                        writer.writerow(dict(window=window, round=n, group=group,
                                             case=case, role=role, **row))
            info["windows"][window] = dict(start=start, end=time_ns(), loads=loads,
                                          kernel=profiles(root / "mac", tools["merged"].parent /
                                                          "examples/profile_replay", 7 if formal else 1))
        os.sched_setaffinity(0, allowed)
    (out / "run.json").write_bytes(encode(info))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("check", "measure"))
    for key in ("base", "solo", "merged", "out"):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    collect(dict(base=args.base.resolve(), solo=args.solo.resolve(), merged=args.merged.resolve()),
            args.out, args.mode == "measure")
