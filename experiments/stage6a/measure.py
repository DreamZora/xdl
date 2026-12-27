"""Paired Fifo2 edit-to-checked-result latency for --sim and --emit sv + Icarus."""

import argparse
import csv
from dataclasses import replace
from hashlib import sha256
from math import ceil
from pathlib import Path
from random import Random
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage5.oracle import _interface
from ..stage5.runner import Compiler, FAULTS
from ..syntax import check
from ..syntax.verify_rtl import ToolFailure
from .oracle import fault_source, load_cases, vectors_text, verify_fault, verify_trace


def prepare(binary, case):
    # Run a correct design once outside the timer. Reuse only the independent
    # testbench and its data, never the emitted RTL or compiled simulator.
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        Compiler(binary).invoke(work, case.source.read_text(), case.params, "sv")
        check.simulate(work, _interface(case), case.vectors)
        files = {name: (work / name).read_bytes() for name in ("tb.sv", "vectors.bin")}
    files["vectors.jsonl"] = vectors_text(case).encode()
    return files


def check_rtl(work, case, fault):
    try:
        check.run_tb(work, top=check.BENCH_TOP)
    except ToolFailure as exc:
        if not fault or exc.tool != "vvp" or exc.code != 1:
            raise
        inputs = check.packed(dict(rst=1, valid_in=1, data_in=8, ready_out=1), case.vectors[6][0])
        if f"sample {FAULTS[case.top][3]} inputs={inputs}\n" not in str(exc):
            raise
    else:
        if fault:
            raise ValueError("expected a pre-edge ready_in mismatch at sample 7")


def timed(binary, mode, case, files, fault):
    source = fault_source(case) if fault else case.source.read_text()
    args = ["--sim", "vectors.jsonl"] if mode == "sim" else ["--emit", "sv", "-o", "dut.sv"]
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, data in files.items():
            (work / name).write_bytes(data)
        (work / "input.xdl").write_text(source)
        start = perf_counter_ns()
        result = subprocess.run([binary, "input.xdl", *args], cwd=work, env={"PATH": ""},
                                capture_output=True, text=True, timeout=15)
        if mode == "sim" and fault:
            verify_fault(case, result)
        else:
            result.check_returncode()
            if result.stderr:
                raise ValueError(result.stderr)
            if mode == "sim":
                verify_trace(case, result.stdout)
            else:
                check_rtl(work, case, fault)
        return (perf_counter_ns() - start) / 1e6


def measure(binary, rounds):
    fifo, = (c for c in load_cases() if c.top == "Fifo2" and not c.params)
    jobs = [("first_valid", 2), ("fill", 3), ("full_trace", 192), ("first_error", 192)]
    cases = {n: replace(fifo, vectors=fifo.vectors[:n]) for _, n in jobs}
    files = {n: prepare(binary, case) for n, case in cases.items()}
    rng = Random(42)
    for r in range(1, rounds + 1):
        rng.shuffle(jobs)
        for name, n in jobs:
            order = rng.sample(("sim", "rtl"), 2)
            times = {mode: timed(binary, mode, cases[n], files[n], name == "first_error")
                     for mode in order}
            yield dict(round=r, scenario=name, first=order[0], samples=n,
                       sim_ms=times["sim"], rtl_ms=times["rtl"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--rounds", type=int, default=101)
    cli.add_argument("--csv", type=Path, required=True)
    args = cli.parse_args()
    if args.rounds < 1:
        cli.error("rounds must be positive")
    binary = args.compiler.resolve(strict=True)
    digest = sha256(binary.read_bytes()).hexdigest()
    version = subprocess.check_output([binary, "--version"], text=True, timeout=10).strip()
    rows = list(measure(binary, args.rounds))
    if sha256(binary.read_bytes()).hexdigest() != digest:
        raise ValueError("compiler changed during measurement")
    print(binary, version, digest)
    with args.csv.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    for scenario in sorted({r["scenario"] for r in rows}):
        for mode in ("sim", "rtl"):
            samples = sorted(r[mode + "_ms"] for r in rows if r["scenario"] == scenario)
            p95 = samples[ceil(len(samples) * .95) - 1]
            print(scenario, mode, len(samples), f"P50 {median(samples):.3f} ms P95 {p95:.3f} ms")


if __name__ == "__main__":
    main()
