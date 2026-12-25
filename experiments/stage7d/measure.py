"""Interleave identical checked replays. One fresh build per engine, case and round."""

import argparse
from contextlib import contextmanager
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .cases import SUITES, prepare, workloads
from .rtl import bench, build_clock, commands
from ..orc.measure import completion

ENGINES = ("rust", "icarus", "verilator")


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def version(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT).splitlines()[0]


def run(args, work):
    start = perf_counter_ns()
    p = subprocess.run(["/usr/bin/time", "-f", "%M", "-o", "rss", *args], cwd=work,
                       capture_output=True, timeout=120)
    elapsed = perf_counter_ns() - start
    if p.returncode:
        raise RuntimeError(f"{args}: {p.returncode} {p.stderr[-1500:]!r} {p.stdout[-500:]!r}")
    return p.stdout, p.stderr, elapsed, int((work / "rss").read_text())


def compare(actual, expected):
    if actual == expected:
        return
    a, b = actual.splitlines(keepends=True), expected.splitlines(keepends=True)
    line = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    raise ValueError(f"sample/record {line + 1}: expected={b[line:line+1]} actual={a[line:line+1]}")


def verify(engine, stdout, stderr, want, count):
    if engine == "rust":
        compare(stdout, want)
        if stderr:
            raise ValueError(stderr)
        return {}
    # Only simulator trailers after the unique end marker are outside the trace.
    data, marker, trailer = stdout.partition(f"end {count}\n".encode())
    if not marker or any(not re.fullmatch(
            rb"(?:tb\.sv:\d+: \$finish called at .*|- tb\.sv:\d+: Verilog \$finish"
            rb"|- S i m u l a t i o n .*|- Verilator: .*)", line)
                         for line in trailer.splitlines()):
        raise ValueError(f"bad completion: {stdout[-250:]!r}")
    compare(data, want)
    times = re.fullmatch(rb"segments (\d+) (\d+) (\d+)\n", stderr)
    if not times:
        raise ValueError(f"missing timing or unexpected diagnostic: {stderr[:400]!r}")
    return dict(zip(("read_ns", "kernel_ns", "write_ns"), map(int, times.groups()), strict=True))


def two(data):
    return data[:data.index(b"\n", data.index(b"\n") + 1) + 1]


def trial(engine, case, work, compiler, jobs, build_cpus, count, rust, rtl, *, batch_size=None):
    args = case.args(compiler)
    row = dict(export_ns=0, lint_ns=0, compile_ns=0, build_kib=0)
    if engine == "rust":
        short = args + ["--sim", "short.jsonl"]
        long = args + ["--sim", "inputs.jsonl"]
        if batch_size is not None:
            long.extend(["--batch-size", str(batch_size)])
        expected = rust
        first = two(rust) + completion("interpreter", 2)
    else:
        lint, build, long = commands(engine, work.parent, jobs)
        if engine == "verilator" and build_cpus:
            build = ["taskset", "-c", build_cpus, *build]
        for field, cmd in [("export_ns", args + ["--emit", "sv", "-o", "dut.sv"]),
                           ("lint_ns", lint), ("compile_ns", build)]:
            _, warnings, row[field], peak = run(cmd, work)
            if warnings:
                raise ValueError(f"{cmd}: {warnings[:500]}")
            row["build_kib"] = max(peak, row["build_kib"])
        short = long + ["+short"]
        expected, first = rtl, two(rtl)
    build_ns = row["export_ns"] + row["lint_ns"] + row["compile_ns"]
    out, err, short_ns, short_rss = run(short, work)
    start = perf_counter_ns()
    verify(engine, out, err, first, 2)
    row["first_two_ns"] = build_ns + short_ns + perf_counter_ns() - start
    out, err, row["run_ns"], row["run_kib"] = run(long, work)
    start = perf_counter_ns()
    row.update(verify(engine, out, err, expected, count))
    row["verify_ns"] = perf_counter_ns() - start
    row["total_ns"] = build_ns + row["run_ns"] + row["verify_ns"]
    row["peak_kib"] = max(short_rss, row["run_kib"], row["build_kib"])
    row["trace_bytes"] = len(expected)
    return row


def prepare_trial(case, root):
    count, rust, rtl, fingerprint = prepare(case, root)
    for short, full in [("short.txt", "pins.txt"), ("short.jsonl", "inputs.jsonl")]:
        (root / short).write_bytes(two((root / full).read_bytes()))
    (root / "tb.sv").write_text(bench(case, count))
    return count, rust, rtl, fingerprint


@contextmanager
def trial_directory(root):
    with TemporaryDirectory(dir=root) as directory:
        work = Path(directory)
        for name in ("short.txt", "short.jsonl", "pins.txt", "inputs.jsonl", "tb.sv"):
            (work / name).symlink_to(root / name)
        yield work


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--csv", type=Path, required=True)
    cli.add_argument("--suite", choices=SUITES, default="base")
    cli.add_argument("--rounds", type=int, default=7)
    cli.add_argument("--jobs", type=int, default=4)
    cli.add_argument("--build-cpus", help="affinity override for the Verilator C++ build only")
    args = cli.parse_args()
    if min(args.jobs, args.rounds) < 1:
        cli.error("positive rounds and jobs required")
    compiler = args.compiler.resolve(strict=True)
    cases = workloads(args.suite)
    sources = {str(p.relative_to(Path.cwd())): digest(p) for c in cases for p in c.sources}
    processor = next(line.split(":")[1].strip() for line in
                     Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name"))
    meta = dict(compiler=digest(compiler), sources=sources, jobs=args.jobs, rounds=args.rounds,
                cpus=sorted(os.sched_getaffinity(0)), build_cpus=args.build_cpus,
                iverilog=version("iverilog", "-V"), verilator=version("verilator", "--version"),
                cxx=version("c++", "--version"), python=platform.python_version(),
                kernel=platform.release(), processor=processor)
    if args.suite != "base":
        meta["suite"] = args.suite
    columns = ("case round position engine samples vector_sha256 export_ns lint_ns compile_ns "
               "first_two_ns run_ns verify_ns total_ns build_kib run_kib peak_kib trace_bytes "
               "read_ns kernel_ns write_ns").split()
    with TemporaryDirectory() as tmp, args.csv.open("w", newline="") as f:
        root = Path(tmp)
        subprocess.run(build_clock(root), check=True)
        writer = csv.DictWriter(f, columns, lineterminator="\n")
        writer.writeheader()
        for index, case in enumerate(cases):
            count, rust, rtl, fingerprint = prepare_trial(case, root)
            for i in range(args.rounds):
                for pos in range(3):
                    engine = ENGINES[(i + pos + index) % 3]
                    with trial_directory(root) as work:
                        row = trial(engine, case, work, compiler, args.jobs, args.build_cpus,
                                    count, rust, rtl)
                    writer.writerow(dict(case=case.name, round=i+1, position=pos+1, engine=engine,
                                         samples=count, vector_sha256=fingerprint, **row))
                    f.flush()
                print(case.name, i+1, count, "matched", flush=True)
    if digest(compiler) != meta["compiler"] or any(digest(Path(p)) != h for p, h in sources.items()):
        raise ValueError("compiler or sources changed during measurement")
    args.csv.with_suffix(".json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
