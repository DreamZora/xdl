"""Pair fresh lowering with a cached plan and fresh state, twice per mode and process."""

import argparse
import csv
import json
import os
from pathlib import Path
import platform
import re
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from .cases import prepare, workloads
from .measure import digest
from .plans import COUNTS
from .sampling import CASES, expected_arithmetic, sources
from .summary import line, ms, read, table

MODES = ("fresh", "shared")
COUNTERS = ("samples", "nodes", *COUNTS, "encoded_bytes")
SHAPE = (*COUNTERS, "capture", "arithmetic")
TIMES = ("model_ns", "kernel_ns")
DURATIONS = tuple(f"{m}_{i}_{t}" for m in MODES for i in (1, 2) for t in TIMES)
FIELDS = ("case", "round", "first", "vector_sha256", *SHAPE, *DURATIONS)


def validate(row, first, size):
    case = row["case"]
    if (row["first"] != first or row["capture"] != "slots"
            or row["arithmetic"] != expected_arithmetic(case)
            or int(row["encoded_bytes"]) != size or int(row["instructions"]) < 0
            or min(int(row[k]) for k in ("slots", "nodes", *DURATIONS)) <= 0):
        raise ValueError(f"{case}: invalid order, plan or timings")


def trial(probe, work, case, first, size):
    flag = "--repeat" if first == "fresh" else "--repeat-reverse"
    process = subprocess.run([probe, "case.json", "checked.jsonl", flag], cwd=work,
                             capture_output=True, check=True, timeout=120)
    raw = json.loads(process.stdout)
    n, sha = CASES[case]
    if process.stderr or any(len(raw[m]) != 2 for m in MODES):
        raise ValueError(f"{case}: invalid replay count or stderr {process.stderr!r}")
    shape = {k: raw["fresh"][0][k] for k in SHAPE}
    row = dict(case=case, first=raw["first"], vector_sha256=sha, **shape)
    for mode in MODES:
        for i, replay in enumerate(raw[mode], 1):
            if (replay["instrumented"] is not False or replay["samples"] != n
                    or any(type(replay[k]) is not int for k in (*COUNTERS, *TIMES))
                    or any(replay[k] != v for k, v in shape.items())):
                raise ValueError(f"{case}: inconsistent ordinary replay for {mode} {i}")
            for key in TIMES:
                row[f"{mode}_{i}_{key}"] = replay[key]
    validate(row, first, size)
    return row


def measure(args):
    probe = args.probe.resolve(strict=True)
    cases = workloads() + workloads("extended")
    processor = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                     if s.startswith("model name"))
    meta = dict(rounds=args.rounds, probe=digest(probe), cpus=sorted(os.sched_getaffinity(0)),
                processor=processor, kernel=platform.release(), python=platform.python_version(),
                sources=sources(cases), encoded_bytes={})
    with TemporaryDirectory() as tmp, args.csv.open("w", newline="") as f:
        work = Path(tmp)
        writer = csv.DictWriter(f, FIELDS, lineterminator="\n")
        writer.writeheader()
        for i, case in enumerate(cases):
            n, expected, _, sha = prepare(case, work)
            size = meta["encoded_bytes"][case.name] = len(expected) + len(str(n)) - 1
            for r in range(args.rounds):
                row = trial(probe, work, case.name, MODES[(i+r) % 2], size)
                writer.writerow(dict(row, round=r+1))
            f.flush()
            if digest(work / "checked.jsonl") != sha:
                raise ValueError(f"{case.name}: inputs changed during replay")
            print(case.name, args.rounds, "pairs matched", flush=True)
    if sources(cases) != meta["sources"] or digest(probe) != meta["probe"]:
        raise ValueError("probe or source changed during replay")
    meta["csv_sha256"] = digest(args.csv)
    args.csv.with_suffix(".json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")


def summary(path, *, source=Path):
    meta = json.loads(path.with_suffix(".json").read_text())
    rounds = meta["rounds"]
    if (rounds < 10 or rounds % 2 or meta["csv_sha256"] != digest(path)
            or meta["sources"] != sources(workloads() + workloads("extended"), source=source)
            or set(meta["encoded_bytes"]) != CASES.keys()
            or not re.fullmatch("[0-9a-f]{64}", meta["probe"])):
        raise ValueError("incomplete rounds, incorrect digest or changed inputs")
    groups = read(path, ("case",), [(case,) for case in CASES], rounds, CASES)
    for i, case in enumerate(CASES):
        rows = groups[case,]
        for row in rows:
            validate(row, MODES[(i+int(row["round"])-1) % 2], meta["encoded_bytes"][case])
            if any(row[key] != rows[0][key] for key in SHAPE):
                raise ValueError(f"{case}: plan changed between rounds")

    table(["负载", "首次建模 µs 重建 / 共享", "重复建模 µs 重建 / 共享",
           "重复建模配对变化", "第二次内核 ms 重建 / 共享", "第二次建模与内核合计变化"])
    for case in CASES:
        rows = groups[case,]

        def pair(key, scale=1):
            return " / ".join(f"{ms(rows, m+'_'+key)*scale:.3f}" for m in MODES)

        def total(row, mode):
            return sum(int(row[f"{mode}_2_{t}"]) for t in TIMES)

        change = median(int(r["shared_2_model_ns"])/int(r["fresh_2_model_ns"]) for r in rows) - 1
        combined = median(total(r, "shared")/total(r, "fresh") for r in rows) - 1
        line(case, pair("1_model_ns", 1000), pair("2_model_ns", 1000),
             f"{change:+.1%}", pair("2_kernel_ns"), f"{combined:+.1%}")
    return groups


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--probe", type=Path)
    cli.add_argument("--rounds", type=int, default=10)
    out = cli.add_mutually_exclusive_group(required=True)
    out.add_argument("--csv", type=Path)
    out.add_argument("--summary", type=Path)
    args = cli.parse_args()
    if args.summary:
        return summary(args.summary)
    if not args.probe or args.rounds < 1 or args.csv.suffix != ".csv":
        cli.error("ordinary probe, positive rounds and a .csv path required")
    for target in (args.csv, args.csv.with_suffix(".json")):
        if target.exists() and target.samefile(args.probe):
            cli.error("output would overwrite the probe")
    measure(args)


if __name__ == "__main__":
    main()
