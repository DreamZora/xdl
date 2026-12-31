"""Recheck the FFT and five compiling mutations across all requested targets."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
from pathlib import Path

from .. import fft
from ..baselines.runner import execute, interface
from ..stage7d.measure import digest, version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--quick", action="store_true", help="interpreter only")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--compare", action="store_true", help="compare a full run to the archive")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.jobs < 1 or (args.json and args.json.resolve() == compiler) or (args.quick and args.compare):
        parser.error("use positive jobs, a separate output, and full replay for --compare")
    rows, details = fft.suite()
    case = interface(fft, rows)
    tools = dict(xumi=version(compiler, "--version"))
    if not args.quick:
        tools.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    report = dict(samples=len(rows), details=details, seed=fft.SEED,
                  compiler=digest(compiler), tools=tools, faults={})
    tasks = [None, *fft.FAULTS]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        runs = pool.map(partial(execute, fft, case, {"interpreter": compiler}, args.quick), tasks)
        for name, result in zip(tasks, runs, strict=True):
            if name is None:
                if not args.quick:
                    mapping = result["mapping"]
                    if (mapping["children"], mapping["registers"], mapping["state_bits"]) != (24, 11, 134):
                        raise ValueError("unexpected design inventory")
                report["design"] = result
                print("Fft4", len(rows), "samples matched on", 1 if args.quick else 9, "paths", flush=True)
            else:
                report["faults"][name] = result
                print(name, *result["first_difference"], flush=True)
    if digest(compiler) != report["compiler"]:
        raise ValueError("compiler changed during replay")
    text = json.dumps(report, indent=2, sort_keys=True)+"\n"
    if args.compare:
        previous = json.loads(Path(__file__).with_name("results.json").read_text())
        current = json.loads(text)
        for item in (previous, current):
            item.pop("compiler")
        if current != previous:
            raise ValueError("different sources, coverage, diagnostics, tools or hardware")
        print("Archived evidence reproduced")
    if args.json:
        args.json.write_text(text)


if __name__ == "__main__":
    main()
