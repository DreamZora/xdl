"""Compare a fixed circuit and every compiling mutation against the same samples."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from importlib import import_module
import json
from pathlib import Path

from ..example_history import ROOT as HISTORY
from ..stage7d.measure import digest, version
from .runner import execute, interface


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name", choices=("fir", "cordic", "fixed", "rle"))
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--orc", type=Path, help="also require ORC on the specified LLVM build")
    cli.add_argument("--quick", action="store_true", help="only run the requested Xumi engines")
    cli.add_argument("--jobs", type=int, default=1, help="parallel independent temporary projects")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binaries = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)
    if args.jobs < 1 or (args.json and args.json.resolve() in binaries.values()):
        cli.error("choose positive jobs and a separate report path")
    spec = import_module(f".{args.name}", __package__)
    rows, details = spec.suite()
    case = interface(spec, rows)
    if not spec.FAULTS:
        raise ValueError("missing negative tests")
    identities = {k: digest(v) for k, v in binaries.items()}
    tools = [version(binaries["interpreter"], "--version")]
    if not args.quick:
        tools += [version("iverilog", "-V"), version("yosys", "-V")]
    paths = len(binaries) + (0 if args.quick else 8)
    report = dict(top=case.name, seed=spec.SEED, tools=tools, engines=identities,
                  samples=len(rows), details=details, paths=paths, faults={})
    tasks = [None, *spec.FAULTS]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        runs = pool.map(partial(execute, spec, case, binaries, args.quick, source_root=HISTORY), tasks)
        for name, item in zip(tasks, runs, strict=True):
            if name is None:
                report["design"] = item
                print(case.name, len(rows), "samples matched on", paths, "paths")
            else:
                report["faults"][name] = item
                print(name, *item["first_difference"])
    if identities != {k: digest(v) for k, v in binaries.items()}:
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
