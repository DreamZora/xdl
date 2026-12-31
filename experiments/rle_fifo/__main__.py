"""Validate original and buffered encoders under identical frame traffic."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

from ..stage7d.measure import digest, version
from .oracle import DEPTHS
from .runner import DIFFERENCES, verify


def run(compiler, jobs, quick):
    fingerprint = digest(compiler)
    tools = dict(compiler=fingerprint, xumi=version(compiler, "--version"))
    if not quick:
        tools.update(iverilog=version("iverilog", "-V"), yosys=version("yosys", "-V"))
    results = dict(quick=quick, tools=tools, cases={})
    shared = {}
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        normal = {d: pool.submit(verify, compiler, d, None, quick) for d in DEPTHS}
        faults = {(d, name): pool.submit(verify, compiler, d, name, quick)
                  for name, errors in DIFFERENCES.items() for d in errors}
        for depth, task in normal.items():
            stats = task.result()
            for phase, data in stats["phases"].items():
                signature = (data["accepted_sha256"], data["delivered_sha256"])
                if signature != shared.setdefault(phase, signature):
                    raise ValueError(f"D={depth}: differing transactions for {phase}")
            stats["faults"] = {name: result.result() for (d, name), result in faults.items()
                               if d == depth}
            results["cases"][str(depth)] = stats
            print(f"D={depth}: {stats['edges']} edges, {len(stats['faults'])} first differences,"
                  f" interpreter{'' if quick else ' and four outputs before and after synthesis'}")
    if digest(compiler) != fingerprint:
        raise ValueError("compiler changed during replay")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--quick", action="store_true", help="interpreter only")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    report = run(args.compiler.resolve(strict=True), args.jobs, args.quick)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
