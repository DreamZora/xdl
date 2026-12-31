"""Alternate two fresh Xumi processes per pair, timing through both checked replies."""

import argparse
import csv
from hashlib import sha256
from itertools import islice
import json
import os
from pathlib import Path
import platform
import re
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..orc.measure import completion, encoded
from .cases import prepare, vectors, workloads
from .interactive import percentiles
from .measure import digest, two, verify, version
from .sampling import BUILDS, CASES, sources
from .summary import line, table

FIELDS = ("case", "round", "first", "baseline_ns", "candidate_ns")
ROUNDS = 404


def reference(case):
    # Recreate both records cheaply when auditing an archive without a compiler.
    rows = list(islice(vectors(case), 2))
    inputs = b"".join(encoded(dict(inputs=pins)) for pins, _, _ in rows)
    expected = b"".join(encoded(dict(sample=i, before=before, after=after))
                        for i, (_, before, after) in enumerate(rows, 1))
    return dict(params=case.params, vector_sha256=CASES[case.name][1], samples=2,
                inputs_sha256=sha256(inputs).hexdigest(),
                expected_sha256=sha256(expected + completion("interpreter", 2)).hexdigest())


def trial(command, work, expected):
    start = perf_counter_ns()
    result = subprocess.run(command, cwd=work, check=True, capture_output=True, timeout=15)
    verify("rust", result.stdout, result.stderr, expected, 2)
    return perf_counter_ns() - start


def order(index, r):
    return BUILDS if (index + r) % 2 == 0 else BUILDS[::-1]


def measure(path, builds, rounds):
    cases = workloads() + workloads("extended")
    processor = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                     if s.startswith("model name"))
    meta = dict(rounds=rounds, cpus=sorted(os.sched_getaffinity(0)), processor=processor,
                kernel=platform.release(), python=platform.python_version(), sources=sources(cases),
                versions=[version(builds[b], "--version") for b in BUILDS], cases={},
                **{b: digest(builds[b]) for b in BUILDS})
    with TemporaryDirectory() as tmp, path.open("w", newline="") as f:
        work = Path(tmp)
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(FIELDS)
        for i, case in enumerate(cases):
            _, rust, _, _ = prepare(case, work)
            inputs = work / "short.jsonl"
            inputs.write_bytes(two((work / "inputs.jsonl").read_bytes()))
            expected = two(rust) + completion("interpreter", 2)
            manifest = meta["cases"][case.name] = reference(case)
            if (digest(inputs) != manifest["inputs_sha256"]
                    or sha256(expected).hexdigest() != manifest["expected_sha256"]):
                raise ValueError(f"{case.name}: different short and full references")
            commands = {b: case.args(builds[b]) + ["--sim", inputs.name] for b in BUILDS}
            for r in range(rounds):
                pair = order(i, r)
                times = {b: trial(commands[b], work, expected) for b in pair}
                writer.writerow([case.name, r+1, pair[0], *(times[b] for b in BUILDS)])
            if digest(inputs) != manifest["inputs_sha256"]:
                raise ValueError(f"{case.name}: changed short input")
            f.flush()
    if meta["sources"] != sources(cases) or any(digest(builds[b]) != meta[b] for b in BUILDS):
        raise ValueError("source or compiler changed during short runs")
    meta["csv_sha256"] = digest(path)
    path.with_suffix(".json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")


def validate(path, *, source=Path):
    meta = json.loads(path.with_suffix(".json").read_text())
    rounds = meta["rounds"]
    cases = workloads() + workloads("extended")
    if (type(rounds) is not int or rounds < ROUNDS or rounds % 2
            or any(not re.fullmatch("[0-9a-f]{64}", meta[b]) for b in BUILDS)
            or not meta["cpus"] or len(meta["versions"]) != 2 or meta["csv_sha256"] != digest(path)
            or meta["sources"] != sources(cases, source=source)
            or meta["cases"] != {c.name: reference(c) for c in cases}):
        raise ValueError("incomplete rounds, invalid build, changed references or CSV")
    with path.open() as f:
        reader = csv.reader(f)
        if tuple(next(reader, [])) != FIELDS:
            raise ValueError("invalid short measurement columns")
        timings = {c.name: ([], []) for c in cases}
        schedule = ([c.name, str(r+1), order(i, r)[0]]
                    for i, c in enumerate(cases) for r in range(rounds))
        for key, row in zip(schedule, reader, strict=True):
            if row[:3] != key or len(row) != len(FIELDS) or min(map(int, row[3:])) <= 0:
                raise ValueError(f"invalid short measurement for {key}")
            for values, ns in zip(timings[key[0]], row[3:], strict=True):
                values.append(int(ns))
    return timings


def summary(path, *, source=Path):
    timings = validate(path, source=source)
    table(["负载", "旧版 P50 / P95 µs", "新版 P50 / P95 µs", "旧版波动带", "P95 变化", "超限"])
    for case, (old, new) in timings.items():
        a, b = percentiles(old)
        c, d = percentiles(new)
        noise = 3 * median(abs(x - a) for x in old) / a
        line(case, f"{a/1000:.3f} / {b/1000:.3f}", f"{c/1000:.3f} / {d/1000:.3f}",
             f"{noise:.1%}", f"{d/b-1:+.1%}", "是" if d > b * (1 + max(0.05, noise)) else "否")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for build in BUILDS:
        cli.add_argument("--" + build, type=Path)
    cli.add_argument("--rounds", type=int, default=ROUNDS)
    out = cli.add_mutually_exclusive_group(required=True)
    out.add_argument("--csv", type=Path)
    out.add_argument("--summary", type=Path)
    args = cli.parse_args()
    if args.summary:
        return summary(args.summary)
    if (not args.baseline or not args.candidate or args.rounds <= 0 or args.rounds % 2
            or args.csv.suffix != ".csv"):
        cli.error("two compilers, positive even rounds and a .csv path required")
    builds = {b: getattr(args, b).resolve(strict=True) for b in BUILDS}
    for target in (args.csv, args.csv.with_suffix(".json")):
        if target.exists() and any(target.samefile(p) for p in builds.values()):
            cli.error("output would overwrite a compiler")
    measure(args.csv, builds, args.rounds)
    if args.rounds >= ROUNDS:
        summary(args.csv)
    else:
        print(f"{args.rounds} smoke pairs per case matched, formal report requires {ROUNDS}")


if __name__ == "__main__":
    main()
