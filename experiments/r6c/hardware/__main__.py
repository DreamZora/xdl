"""Replay the two DmaSoc cores before and after synthesis on three reviewed programs."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
from pathlib import Path

from ...stage7d.measure import digest, version
from . import CORES, NAMES, PROFILES, TARGETS
from .report import ARCHIVE, differences, review
from .runner import verify


def run(compiler, names, targets, jobs):
    tools = dict(compiler_sha256=digest(compiler), yosys=version("yosys", "-V"),
                 iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"))
    projects, costs, inputs = {n: {} for n in names}, {n: {} for n in names}, {}
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        work = {pool.submit(verify, compiler, n, t): (n, t) for n in names for t in targets}
        for item in as_completed(work):
            name, target = work[item]
            try:
                stimulus, result, cost = item.result()
                if inputs.setdefault(name, stimulus) != stimulus:
                    raise ValueError("different stimulus across targets")
            except Exception as exc:
                for pending in work:
                    pending.cancel()
                raise RuntimeError(f"{name} {target}: {exc}") from exc
            projects[name][target] = result
            costs[name][target] = cost
            print(name, target, "raw + mapped PASS", result["mapped"],
                  "depth", result["logic"]["depth"], flush=True)
    if digest(compiler) != tools["compiler_sha256"]:
        raise ValueError("compiler changed during replay")
    return dict(projects=projects, tools=tools, inputs=inputs, delta=differences(projects)), costs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--core", choices=CORES)
    parser.add_argument("--profile", choices=PROFILES)
    parser.add_argument("--target", choices=TARGETS)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--cost", type=Path)
    parser.add_argument("--check", type=Path, const=ARCHIVE, nargs="?",
                        help="recompute complete stimuli, add --compiler to repeat exports")
    args = parser.parse_args()
    if args.check:
        if args.core or args.profile or args.target or args.json or args.cost:
            parser.error("--check needs a complete report only")
        compiler = args.compiler.resolve(strict=True) if args.compiler else None
        print(json.dumps(review(json.loads(args.check.read_text()), compiler), sort_keys=True))
        return
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    compiler = (args.compiler or Path("target/release/xumi")).resolve(strict=True)
    paths = [p.resolve() for p in (args.json, args.cost, compiler) if p]
    if len(set(paths)) != len(paths):
        parser.error("compiler, report and cost need distinct files")
    names = [n for n in NAMES if args.core in (None, n.split("/")[0])
             and args.profile in (None, n.split("/")[1])]
    report, costs = run(compiler, names, [args.target] if args.target else TARGETS, args.jobs)
    for path, payload in ((args.json, report), (args.cost, costs)):
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
