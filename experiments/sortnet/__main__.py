"""Compare the good design and two compiling mutations across nine paths."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
from pathlib import Path

from ..baselines.runner import execute, interface
from ..stage7d.measure import digest, version
from . import oracle
from .generate import TOP, render


def run(compiler, quick, jobs):
    if TOP.read_text() != render():
        raise ValueError("stale Sort8.xdl, regenerate with python3 -m experiments.sortnet.generate")
    rows, details = oracle.suite()
    case = interface(oracle, rows)
    checksum = digest(compiler)
    tools = {"xdl": version(compiler, "--version")}
    if not quick:
        tools.update(iverilog=version("iverilog", "-V"), yosys=version("yosys", "-V"))
    invoke = partial(execute, oracle, case, dict(interpreter=compiler), quick)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        design, *failures = pool.map(invoke, [None, *oracle.FAULTS])
    if digest(compiler) != checksum:
        raise ValueError("compiler changed during replay")
    if not quick:
        if design["mapping"]["state_bits"] != 303 or design["mapping"]["children"] != 32:
            raise ValueError("unexpected state or instance count")
        for item in (design, *failures):
            if set(item["hardware"]) != {"v", "sv", "rtlil", "gates"}:
                raise ValueError("not all hardware targets were checked")
    return dict(edges=len(rows), details=details, tools=tools, compiler=checksum, design=design,
                paths=1 if quick else 9, faults=dict(zip(oracle.FAULTS, failures, strict=True)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3), default=1)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--quick", action="store_true", help="interpreter only")
    mode.add_argument("--record", action="store_true", help="update the full evidence")
    mode.add_argument("--compare", action="store_true", help="verify the saved observations")
    args = parser.parse_args()
    report = run(args.compiler.resolve(strict=True), args.quick, args.jobs)
    saved = Path(__file__).with_name("results.json")
    if args.record:
        saved.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if args.compare:
        old = json.loads(saved.read_text())
        if old["compiler"] != report["compiler"]:
            print("Compiler binary differs. Comparing outputs, versions, counts and first differences.")
        if old | {"compiler": report["compiler"]} != json.loads(json.dumps(report)):
            raise ValueError(f"replay differs from {saved}")
    print(f"Sort8: {report['edges']} samples × {report['paths']} paths, {report['details']}")
    for name, mutation in report["faults"].items():
        print(name, *mutation["first_difference"])


if __name__ == "__main__":
    main()
