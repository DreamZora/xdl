"""Run full equivalence samples, short checks or paired edit measurements."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...baselines.measure import measure
from ...stage7d.measure import digest, version
from .cases import CASES
from .check import LIB, check, prepare


def costs(binary):
    results = {}
    for top in CASES:
        results[top] = {}
        for component, form in [(False, "explicit"), (True, "component")]:
            with TemporaryDirectory() as tmp:
                spec, _ = prepare(Path(tmp), top, component)
                results[top][form] = measure(binary, spec, 101, 7)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--json", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--quick", action="store_true", help="omit hardware replay")
    mode.add_argument("--cost", action="store_true", help="independent interpreter measurement")
    args = parser.parse_args()
    binary = args.compiler.resolve()
    if args.cost:
        if args.orc:
            parser.error("--cost measures the interpreter only")
        report = costs(binary)
    else:
        binaries = {"interpreter": binary}
        if args.orc:
            binaries["orc"] = args.orc.resolve()
        report = dict(quick=args.quick, library=dict(bytes=LIB.stat().st_size,
                      lines=len(LIB.read_text().splitlines()), sha256=digest(LIB)),
                      engines={k: dict(sha256=digest(v), version=version(v, "--version"))
                               for k, v in binaries.items()})
        if not args.quick:
            report.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {top: pool.submit(check, top, binaries, args.quick) for top in CASES}
            report["cases"] = {top: job.result() for top, job in jobs.items()}
        if any(digest(v) != report["engines"][k]["sha256"] for k, v in binaries.items()):
            raise ValueError("compiler changed during run")
    if args.json:
        args.json.write_text(json.dumps(report, indent=None if args.cost else 2, sort_keys=True) + "\n")
    print("WordEnable", "cost" if args.cost else ", ".join(binaries), ", ".join(CASES), "passed")


if __name__ == "__main__":
    main()
