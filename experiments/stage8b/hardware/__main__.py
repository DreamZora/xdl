"""Compare Rust outputs against pinned 8b storage vectors before and after synthesis."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path

from ...stage7d.measure import digest, version
from .runner import CORPUS, TARGETS, describe, inventory, verify


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--quick", action="store_true", help="five 8-bit cases and all mutations")
    cli.add_argument("--target", choices=TARGETS, help="limit replay to one hardware format")
    cli.add_argument("--rtlil-forwarding", action="store_true",
                     help="expect experimental-rtlil-forwarding state for word-level read_new")
    cli.add_argument("--jobs", type=int, default=1)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.jobs < 1 or args.json and args.json.resolve() == binary:
        cli.error("choose positive jobs and a separate report path")
    tasks = inventory(args.quick)
    targets = (args.target,) if args.target else TARGETS
    if args.rtlil_forwarding and "rtlil" not in targets:
        cli.error("--rtlil-forwarding needs the rtlil target")
    designs = {name: describe(task) for name, task in tasks.items()}
    samples = sum(d["samples"] for d in designs.values() if d["first_difference"] is None)
    faults = sum(d["first_difference"] is not None for d in designs.values())
    report = dict(compiler=digest(binary), targets=targets, quick=args.quick,
                  tools=[version(binary, "--version"), version("iverilog", "-V"), version("yosys", "-V")],
                  corpus_sha256=CORPUS, designs=designs, samples=samples, faults=faults)
    if args.rtlil_forwarding:
        report["rtlil_forwarding"] = True
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = {pool.submit(verify, binary, name, task, t, args.rtlil_forwarding): (name, t)
                   for name, task in tasks.items() for t in targets}
        try:
            for future in as_completed(futures):
                name, target = futures[future]
                designs[name]["hardware"][target] = future.result()
        finally:
            for future in futures:
                future.cancel()
    if report["compiler"] != digest(binary):
        raise ValueError("compiler changed during the run")
    if args.json:
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    for target in targets:
        print(target, len(designs)-faults, "cases", samples, "samples and", faults,
              "mutations passed before and after synthesis")


if __name__ == "__main__":
    main()
