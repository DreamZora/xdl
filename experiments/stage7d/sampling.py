"""Pair full-trace capture kernels, separately profiling sampling and allocations."""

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

from .cases import EXTENDED, FROZEN, prepare, workloads
from .measure import digest, run, version
from .profile import capture_mode, probe
from .summary import line, ms, read, spread, table

CASES = FROZEN | EXTENDED
BUILDS = ("baseline", "candidate")
BINARIES = (*BUILDS, "baseline_profile", "candidate_profile")
PARTS = ("settle_ns", "observe_ns", "commit_ns", "dispatch_ns")
ORDINARY = ("nodes", "build_ns", "model_ns", "decode_ns", "kernel_ns",
            "check_ns", "encode_ns", "encoded_bytes")
PROFILE = ("settles", *PARTS, "allocations", "allocated_bytes")
FIELDS = ("case", "round", "first", "build", "capture", "samples", "vector_sha256",
          *ORDINARY, "peak_kib", "instrumented_ns", *PROFILE)


def sources(cases):
    return {str(p.relative_to(Path.cwd())): digest(p) for case in cases for p in case.sources}


def validate(row, clocked, size):
    n = int(row["samples"])
    capture = "slots" if row["build"] == "candidate" else "maps"
    if (row["capture"] != capture or int(row["encoded_bytes"]) != size
            or int(row["settles"]) != (2*n-1 if clocked else n)
            or sum(int(row[k]) for k in PARTS) != int(row["instrumented_ns"])
            or any(int(row[k]) <= 0 for k in ("nodes", "peak_kib", "kernel_ns", "observe_ns"))
            or any(int(row[k]) < 0 for k in (*ORDINARY, *PROFILE))):
        raise ValueError(f"{row['case']}: invalid {capture} capture or profile")


def pair(paths, order, work, n, expected):
    # Keep ordinary probes adjacent. The instrumented pair runs in reverse
    # order and never contributes to throughput or ordinary process peak RSS.
    ordinary = {}
    for build in order:
        data, err, _, peak = run([paths[build], "case.json", "checked.jsonl"], work)
        raw = json.loads(data)
        if err or raw["instrumented"] is not False or raw["samples"] != n:
            raise ValueError(f"{build}: invalid ordinary probe {raw} {err!r}")
        ordinary[build] = dict(raw, peak_kib=peak)
    for build in reversed(order):
        detail = probe(paths[build+"_profile"], work, n, expected, True)
        raw = ordinary[build]
        raw["capture"] = capture_mode(raw, detail)
        if any(raw[k] != detail[k] for k in ("nodes", "encoded_bytes")):
            raise ValueError(f"{build}: inconsistent plain and instrumented builds")
        raw.update(instrumented_ns=detail["kernel_ns"], **{k: detail[k] for k in PROFILE})
    return ordinary


def measure(args):
    paths = {key: getattr(args, key).resolve(strict=True) for key in BINARIES}
    cases = workloads() + workloads("extended")
    processor = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                     if s.startswith("model name"))
    meta = dict(rounds=args.rounds, cpus=sorted(os.sched_getaffinity(0)), processor=processor,
                kernel=platform.release(), python=platform.python_version(),
                time=version("/usr/bin/time", "--version"), sources=sources(cases),
                encoded_bytes={}, **{k: digest(p) for k, p in paths.items()})
    with TemporaryDirectory() as tmp, args.csv.open("w", newline="") as f:
        work = Path(tmp)
        writer = csv.DictWriter(f, FIELDS, lineterminator="\n")
        writer.writeheader()
        for i, case in enumerate(cases):
            n, expected, _, sha = prepare(case, work)
            # CLI inputs-only completion has checked=0. Probes require all n checks.
            size = meta["encoded_bytes"][case.name] = len(expected) + len(str(n)) - 1
            nodes = None
            for r in range(args.rounds):
                order = BUILDS if (i+r) % 2 == 0 else BUILDS[::-1]
                results = pair(paths, order, work, n, expected)
                for build, raw in results.items():
                    if nodes is not None and raw["nodes"] != nodes:
                        raise ValueError(f"{case.name}: inconsistent node count")
                    nodes = raw["nodes"]
                    row = dict(case=case.name, round=r+1, first=order[0], build=build,
                               samples=n, vector_sha256=sha, capture=raw["capture"],
                               **{k: raw[k] for k in (*ORDINARY, "peak_kib", "instrumented_ns", *PROFILE)})
                    validate(row, "rst" in case.inputs, size)
                    writer.writerow(row)
                f.flush()
            if digest(work / "checked.jsonl") != sha:
                raise ValueError(f"{case.name}: inputs changed during replay")
            print(case.name, args.rounds, "pairs matched", flush=True)
    if sources(cases) != meta["sources"] or any(digest(p) != meta[k] for k, p in paths.items()):
        raise ValueError("probe or source changed during replay")
    meta["csv_sha256"] = digest(args.csv)
    args.csv.with_suffix(".json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")


def summary(path):
    meta = json.loads(path.with_suffix(".json").read_text())
    rounds = meta["rounds"]
    cases = workloads() + workloads("extended")
    if (rounds < 10 or rounds % 2 or meta["csv_sha256"] != digest(path)
            or meta["sources"] != sources(cases) or set(meta["encoded_bytes"]) != CASES.keys()
            or any(not re.fullmatch("[0-9a-f]{64}", meta[b]) for b in BINARIES)):
        raise ValueError("incomplete rounds, incorrect digest or changed inputs")
    groups = read(path, ("case", "build"), product(CASES, BUILDS), rounds, CASES)
    for i, case in enumerate(cases):
        nodes = set()
        for build in BUILDS:
            rows = groups[case.name, build]
            rows.sort(key=lambda row: int(row["round"]))
            for r, row in enumerate(rows):
                validate(row, "rst" in case.inputs, meta["encoded_bytes"][case.name])
                nodes.add(int(row["nodes"]))
                if row["first"] != BUILDS[(i+r) % 2] or len(nodes) > 1:
                    raise ValueError(f"{case.name}: incorrect order or node count")
    table(["负载", "样本", "旧内核 ms / 波动带", "新内核 ms / 波动带",
           "配对变化", "采样 ms 旧 / 新", "峰值 KiB 旧 / 新"])
    for case, (n, _) in CASES.items():
        pair_rows = [groups[case, build] for build in BUILDS]
        change = median(int(b["kernel_ns"])/int(a["kernel_ns"]) for a, b in zip(*pair_rows)) - 1
        kernel = [f"{ms(rows, 'kernel_ns'):.3f} / {spread(rows, 'kernel_ns')[1]:.1f}%"
                  for rows in pair_rows]
        line(case, n, *kernel, f"{change:+.1%}",
             " / ".join(f"{ms(rows, 'observe_ns'):.3f}" for rows in pair_rows),
             " / ".join(f"{median(int(r['peak_kib']) for r in rows):g}" for rows in pair_rows))
    print()
    table(["负载", "每样本分配次数 旧 / 新", "每样本请求字节 旧 / 新"])
    for case, (n, _) in CASES.items():
        def per_sample(field, digits):
            return " / ".join(f"{median(int(r[field]) for r in groups[case, b])/n:.{digits}f}"
                              for b in BUILDS)
        # Two requests per trace are still nonzero on the longest workload.
        line(case, per_sample("allocations", 6), per_sample("allocated_bytes", 3))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in BINARIES:
        cli.add_argument("--" + key.replace("_", "-"), type=Path)
    cli.add_argument("--rounds", type=int, default=10)
    out = cli.add_mutually_exclusive_group(required=True)
    out.add_argument("--csv", type=Path)
    out.add_argument("--summary", type=Path)
    args = cli.parse_args()
    if args.summary:
        return summary(args.summary)
    if (not all(getattr(args, k) for k in BINARIES) or args.rounds < 1
            or args.csv.suffix != ".csv"):
        cli.error("four probes, positive rounds and a .csv path required")
    for target in (args.csv, args.csv.with_suffix(".json")):
        if target.exists() and any(target.samefile(getattr(args, k)) for k in BINARIES):
            cli.error("output would overwrite a probe")
    measure(args)


if __name__ == "__main__":
    main()
