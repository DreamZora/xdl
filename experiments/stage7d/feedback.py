"""Balance full source-to-verified-result runs, including tool startup and output."""

import argparse
import csv
from itertools import product
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from .cases import workloads
from .measure import digest, prepare_trial, trial, trial_directory, version
from .rtl import build_clock
from .sampling import BUILDS, CASES, sources
from .summary import line, ms, read, spread, table

MODES = ("baseline", "default", "batch", "icarus")
FIELDS = ("case round position mode samples vector_sha256 export_ns lint_ns compile_ns "
          "first_two_ns run_ns verify_ns total_ns build_kib run_kib peak_kib trace_bytes "
          "read_ns kernel_ns write_ns").split()


def order(index, r):
    # A four-row Williams design balances positions and immediate predecessors.
    return [MODES[(i + index + r) % 4] for i in (0, 1, 3, 2)]


def measure(path, builds, rounds):
    cases = workloads() + workloads("extended")
    identity = {k: digest(v) for k, v in builds.items()}
    meta = dict(**identity, sources=sources(cases), rounds=rounds, batch_size=256,
                cpus=sorted(os.sched_getaffinity(0)), kernel=platform.release(),
                python=platform.python_version(), iverilog=version("iverilog", "-V"),
                time=version("/usr/bin/time", "--version"))
    with TemporaryDirectory() as tmp, path.open("w", newline="") as f:
        root = Path(tmp)
        subprocess.run(build_clock(root), check=True)
        writer = csv.DictWriter(f, FIELDS, lineterminator="\n")
        writer.writeheader()
        for index, case in enumerate(cases):
            count, rust, rtl, sha = prepare_trial(case, root)
            for r in range(rounds):
                for pos, mode in enumerate(order(index, r), 1):
                    compiler = builds["baseline" if mode == "baseline" else "candidate"]
                    engine = "icarus" if mode == "icarus" else "rust"
                    with trial_directory(root) as work:
                        row = trial(engine, case, work, compiler, 1, None, count, rust, rtl,
                                    batch_size=meta["batch_size"] if mode == "batch" else None)
                    writer.writerow(dict(case=case.name, round=r+1, position=pos, mode=mode,
                                         samples=count, vector_sha256=sha, **row))
                f.flush()
            print(case.name, rounds, "balanced rounds matched", flush=True)
    if sources(cases) != meta["sources"] or any(digest(p) != identity[k] for k, p in builds.items()):
        raise ValueError("compiler or input changed during measurement")
    meta["csv_sha256"] = digest(path)
    path.with_suffix(".json").write_text(json.dumps(meta, sort_keys=True, indent=2) + "\n")


def validate_trial(row, rtl):
    build = [int(row[k + "_ns"]) for k in ("export", "lint", "compile")]
    elapsed = sum(build) + int(row["run_ns"]) + int(row["verify_ns"])
    segments = [row[k + "_ns"] for k in ("read", "kernel", "write")]
    if (elapsed != int(row["total_ns"]) or int(row["first_two_ns"]) <= sum(build)
            or min(int(row[k]) for k in ("run_ns", "verify_ns", "run_kib", "trace_bytes")) <= 0
            or int(row["peak_kib"]) < max(int(row["run_kib"]), int(row["build_kib"]))
            or (rtl and (min(build) <= 0 or min(map(int, segments)) <= 0 or int(row["build_kib"]) <= 0))
            or (not rtl and (any(build) or any(segments) or int(row["build_kib"]) != 0))):
        raise ValueError("invalid build, execution, verification or memory accounting")


def summary(path, *, source=Path):
    meta = json.loads(path.with_suffix(".json").read_text())
    rounds = meta["rounds"]
    if (rounds < 12 or rounds % 4 or meta["batch_size"] != 256
            or meta["sources"] != sources(workloads() + workloads("extended"), source=source)
            or meta["csv_sha256"] != digest(path)):
        raise ValueError("incomplete or changed feedback comparison")
    data = read(path, ("case", "mode"), product(CASES, MODES), rounds, CASES)
    table(["负载", "旧版 ms / 波动带", "默认 ms / 波动带", "批量 ms / 波动带", "Icarus ms / 波动带",
           "默认对旧版", "批量对默认", "默认对 Icarus", "批量对 Icarus"])
    for i, name in enumerate(CASES):
        sizes = set()
        for mode in MODES:
            rows = data[name, mode]
            rows.sort(key=lambda r: int(r["round"]))
            for r, row in enumerate(rows):
                if int(row["position"]) != order(i, r).index(mode) + 1:
                    raise ValueError(f"{name}: incorrect schedule")
                validate_trial(row, mode == "icarus")
                if mode != "icarus":
                    sizes.add(row["trace_bytes"])
        if len(sizes) != 1:
            raise ValueError(f"{name}: inconsistent JSONL size")
        groups = [data[name, mode] for mode in MODES]
        changes = [median(int(y["total_ns"]) / int(x["total_ns"])
                          for x, y in zip(groups[a], groups[b])) - 1
                   for a, b in [(0, 1), (1, 2), (3, 1), (3, 2)]]
        line(name, *(f"{ms(g, 'total_ns'):.3f} / {spread(g, 'total_ns')[1]:.1f}%" for g in groups),
             *(f"{d:+.1%}" for d in changes))
    return data


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in BUILDS:
        cli.add_argument("--" + key, type=Path)
    cli.add_argument("--rounds", type=int, default=12)
    output = cli.add_mutually_exclusive_group(required=True)
    output.add_argument("--csv", type=Path)
    output.add_argument("--summary", type=Path)
    args = cli.parse_args()
    if args.summary:
        summary(args.summary)
    else:
        if (not args.baseline or not args.candidate or args.rounds <= 0 or args.rounds % 4
                or args.csv.suffix != ".csv"):
            cli.error("require two compilers, a positive multiple of four rounds and a CSV file")
        builds = {k: getattr(args, k).resolve(strict=True) for k in BUILDS}
        for target in (args.csv, args.csv.with_suffix(".json")):
            if target.exists() and any(target.samefile(p) for p in builds.values()):
                cli.error("output would overwrite a compiler")
        measure(args.csv, builds, args.rounds)
        if args.rounds >= 12:
            summary(args.csv)
