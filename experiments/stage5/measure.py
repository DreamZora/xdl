"""Time paired fresh processes through RTL export. Check each output outside the timer."""

import argparse
import csv
from hashlib import sha256
import os
from pathlib import Path
from random import Random
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..syntax.verify_rtl import ROOT
from .oracle import load_cases, validate


def export(work, command, case, target):
    src = work / "input.xum"
    src.write_bytes(case.source.read_bytes())
    out = work / f"dut.{target}"
    args = [*command, src.name, "--emit", target, "-o", out.name]
    for k, value in case.params.items():
        args.extend(["-P", f"{k}={value}"])
    start = perf_counter_ns()
    subprocess.run(args, cwd=work, capture_output=True, check=True, timeout=15)
    elapsed = (perf_counter_ns() - start) / 1e6
    return elapsed, out.read_bytes()


def measure(compiler, rounds):
    # Both tools receive the same environment, current directory layout and
    # relative file names. No RTL regeneration during independent validation.
    os.environ["PYTHONPATH"] = str(ROOT)
    commands = {"rust": [str(compiler)], "python": [sys.executable, "-m", "experiments.syntax"]}
    cases = load_cases()
    jobs = [(i, target) for i in range(len(cases)) for target in ("sv", "v")]
    expected = {}
    rng = Random(42)
    for r in range(1, rounds + 1):
        rng.shuffle(jobs)
        for i, target in jobs:
            case = cases[i]
            order = rng.sample(list(commands), 2)
            times = {}
            key = i, target
            for name in order:
                with TemporaryDirectory() as tmp:
                    work = Path(tmp)
                    times[name], data = export(work, commands[name], case, target)
                    if key not in expected:
                        validate(work, case, target)
                        expected[key] = data
                    elif expected[key] != data:
                        raise ValueError(f"RTL differs for {name}, {target}, manifest row {i+2}")
            yield dict(round=r, manifest_row=i+2, top=case.top, target=target, first=order[0],
                       python_ms=times["python"], rust_ms=times["rust"], bytes=len(data),
                       rtl_sha256=sha256(data).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--csv", type=Path, required=True)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("expected positive rounds")
    compiler = args.compiler.resolve(strict=True)
    digest = sha256(compiler.read_bytes()).hexdigest()
    rows = list(measure(compiler, args.rounds))
    if sha256(compiler.read_bytes()).hexdigest() != digest:
        raise ValueError("compiler changed during measurement")
    print(compiler, digest)
    with args.csv.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    for target in ("sv", "v"):
        for name in ("python", "rust"):
            samples = [r[name + "_ms"] for r in rows if r["target"] == target]
            print(target, name, len(samples), f"median {median(samples):.3f} ms")


if __name__ == "__main__":
    main()
