"""Compare two ordinary slot-replay probes, separating model creation from execution."""

import argparse
import csv
from itertools import product
import json
import os
from pathlib import Path
import platform
import re
from statistics import median
from tempfile import TemporaryDirectory

from .cases import prepare, workloads
from .measure import digest, run, version
from .sampling import BUILDS, CASES, ORDINARY, expected_arithmetic, sources
from .summary import line, ms, read, spread, table

COUNTS = ("slots", "instructions")
FIELDS = ("case", "round", "first", "build", "samples", "vector_sha256", "capture",
          "arithmetic", *ORDINARY, "peak_kib", *COUNTS)


def validate(row, size):
    case = row["case"]
    if (row["capture"] != "slots" or row["arithmetic"] != expected_arithmetic(case)
            or int(row["encoded_bytes"]) != size
            or any(int(row[k]) <= 0 for k in ("nodes", "model_ns", "kernel_ns", "peak_kib"))
            or any(int(row[k]) < 0 for k in ORDINARY)
            or any(row[k] != "" and int(row[k]) < 0 for k in COUNTS)):
        raise ValueError(f"{case}: inconsistent replay or invalid measurements")


def ordinary(path, work, case, size):
    data, err, _, peak = run([path, "case.json", "checked.jsonl"], work)
    raw = json.loads(data)
    if (err or raw["instrumented"] is not False or raw["samples"] != CASES[case][0]
            or any(type(raw[k]) is not int for k in (*ORDINARY, *COUNTS) if k in raw)):
        raise ValueError(f"{case}: invalid ordinary probe {raw} {err!r}")
    row = dict(case=case, peak_kib=peak, capture=raw["capture"], arithmetic=raw["arithmetic"],
               **{k: raw[k] for k in ORDINARY}, **{k: raw.get(k, "") for k in COUNTS})
    validate(row, size)
    return row


def measure(args):
    paths = {b: getattr(args, b).resolve(strict=True) for b in BUILDS}
    cases = workloads() + workloads("extended")
    processor = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                     if s.startswith("model name"))
    meta = dict(rounds=args.rounds, cpus=sorted(os.sched_getaffinity(0)), processor=processor,
                kernel=platform.release(), python=platform.python_version(),
                time=version("/usr/bin/time", "--version"), sources=sources(cases),
                encoded_bytes={}, **{b: digest(p) for b, p in paths.items()})
    with TemporaryDirectory() as tmp, args.csv.open("w", newline="") as f:
        work = Path(tmp)
        writer = csv.DictWriter(f, FIELDS, lineterminator="\n")
        writer.writeheader()
        for i, case in enumerate(cases):
            n, expected, _, sha = prepare(case, work)
            size = meta["encoded_bytes"][case.name] = len(expected) + len(str(n)) - 1
            for r in range(args.rounds):
                order = BUILDS if (i+r) % 2 == 0 else BUILDS[::-1]
                for build in order:
                    row = ordinary(paths[build], work, case.name, size)
                    writer.writerow(dict(row, round=r+1, first=order[0], build=build,
                                         samples=n, vector_sha256=sha))
                f.flush()
            if digest(work / "checked.jsonl") != sha:
                raise ValueError(f"{case.name}: inputs changed during replay")
            print(case.name, args.rounds, "pairs matched", flush=True)
    if sources(cases) != meta["sources"] or any(digest(p) != meta[b] for b, p in paths.items()):
        raise ValueError("probe or source changed during replay")
    meta["csv_sha256"] = digest(args.csv)
    args.csv.with_suffix(".json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")


def summary(path, *, source=Path):
    meta = json.loads(path.with_suffix(".json").read_text())
    rounds = meta["rounds"]
    if (rounds < 10 or rounds % 2 or meta["csv_sha256"] != digest(path)
            or meta["sources"] != sources(workloads() + workloads("extended"), source=source)
            or set(meta["encoded_bytes"]) != CASES.keys()
            or any(not re.fullmatch("[0-9a-f]{64}", meta[b]) for b in BUILDS)):
        raise ValueError("incomplete rounds, incorrect digest or changed inputs")
    groups = read(path, ("case", "build"), product(CASES, BUILDS), rounds, CASES)
    for i, case in enumerate(CASES):
        nodes = set()
        for build in BUILDS:
            rows = groups[case, build]
            rows.sort(key=lambda row: int(row["round"]))
            for r, row in enumerate(rows):
                validate(row, meta["encoded_bytes"][case])
                nodes.add(row["nodes"])
                if (row["first"] != BUILDS[(i+r) % 2] or len(nodes) != 1
                        or any(row[k] != rows[0][k] for k in COUNTS)):
                    raise ValueError(f"{case}: inconsistent order, graph or plan size")

    for field, name, scale in (("model_ns", "建模 µs", 1000), ("kernel_ns", "内核 ms", 1)):
        table(["负载", f"旧{name} / 波动带", f"新{name} / 波动带", "配对变化"])
        for case in CASES:
            pair = [groups[case, b] for b in BUILDS]
            change = median(int(b[field])/int(a[field]) for a, b in zip(*pair)) - 1
            line(case, *(f"{ms(rows, field)*scale:.3f} / {spread(rows, field)[1]:.1f}%"
                         for rows in pair), f"{change:+.1%}")
        print()
    table(["负载", "节点", "槽位 旧 / 新", "指令 旧 / 新", "峰值 KiB 旧 / 新"])
    for case in CASES:
        pair = [groups[case, b] for b in BUILDS]
        line(case, pair[0][0]["nodes"],
             *(" / ".join(rows[0][k] or "—" for rows in pair) for k in COUNTS),
             " / ".join(f"{median(int(r['peak_kib']) for r in rows):g}" for rows in pair))
    return groups


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in BUILDS:
        cli.add_argument("--" + key, type=Path)
    cli.add_argument("--rounds", type=int, default=10)
    out = cli.add_mutually_exclusive_group(required=True)
    out.add_argument("--csv", type=Path)
    out.add_argument("--summary", type=Path)
    args = cli.parse_args()
    if args.summary:
        return summary(args.summary)
    if not args.baseline or not args.candidate or args.rounds < 1 or args.csv.suffix != ".csv":
        cli.error("two probes, positive rounds and a .csv path required")
    for target in (args.csv, args.csv.with_suffix(".json")):
        if target.exists() and any(target.samefile(getattr(args, k)) for k in BUILDS):
            cli.error("output would overwrite a probe")
    measure(args)


if __name__ == "__main__":
    main()
