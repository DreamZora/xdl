"""Replay each independently emitted native MCU before and after synthesis."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
from pathlib import Path

from ...stage7d.measure import digest, version
from ...stage8a.system_netlist import TARGETS
from .report import CASES, review
from .runner import verify
from .structure import DEPTH


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, help="Xumi binary. With --check, also reproduce all exports")
    parser.add_argument("--only", choices=CASES, action="append")
    parser.add_argument("--target", choices=TARGETS, action="append")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--cost", type=Path)
    parser.add_argument("--check", type=Path, help="check a complete report without running HDL tools")
    args = parser.parse_args()
    if args.check:
        if args.only or args.target or args.json or args.cost:
            parser.error("--check expects only a complete report")
        binary = args.compiler.resolve(strict=True) if args.compiler else None
        print(json.dumps(review(args.check, binary), sort_keys=True))
        return
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.json and args.cost and args.json.resolve() == args.cost.resolve():
        parser.error("--json and --cost require separate files")
    compiler = (args.compiler or Path("target/release/xumi")).resolve(strict=True)
    cases = list(dict.fromkeys(args.only or CASES))
    targets = list(dict.fromkeys(args.target or TARGETS))
    inputs, results, costs = {}, {n: {} for n in cases}, {n: {} for n in cases}
    tools = dict(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"),
                 vvp=version("vvp", "-V"), compiler_sha256=digest(compiler))
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        tasks = {pool.submit(verify, compiler, n, t): (n, t) for n in cases for t in targets}
        for task in as_completed(tasks):
            name, target = tasks[task]
            try:
                stimulus, result, cost = task.result()
            except Exception as exc:
                for pending in tasks:
                    pending.cancel()
                raise RuntimeError(f"{name} {target}: {exc}") from exc
            if inputs.setdefault(name, stimulus) != stimulus:
                raise ValueError(f"{name} {target}: different stimulus")
            results[name][target] = result
            costs[name][target] = cost
            print(f"{name} {target} {stimulus['samples']}+{DEPTH} raw + mapped PASS", flush=True)
    if digest(compiler) != tools["compiler_sha256"]:
        raise ValueError("compiler changed during replay")
    report = dict(inputs=inputs, projects=results, tools=tools)
    for path, data in ((args.json, report), (args.cost, costs)):
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
