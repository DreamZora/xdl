"""Independently check fixed shifts, repetition and variable distances."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT
from .runner import HERE, jobs, limits, run_case
from .unknown import verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"target/p48/word/release/xdl")
    parser.add_argument("--orc", type=Path, default=ROOT/"target/p48/jit/release/xdl")
    parser.add_argument("--baseline", type=Path, default=ROOT/"target/release/xdl")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--quick", action="store_true", help="omit Yosys and Icarus")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    tools = {name: getattr(args, name).resolve(strict=True) for name in ("compiler", "orc", "baseline")}
    result = dict(tools={k: digest(v) for k, v in tools.items()},
                  unknown=verify(tools["compiler"], tools["baseline"], args.quick),
                  errors=limits(tools["compiler"], tools["baseline"]), cases={})
    print("Four-state events per design", result["unknown"]["events"], flush=True)

    def run(job):
        case, variant = job
        key = case.key + "/" + variant
        row = run_case(case, variant, quick=args.quick, **tools)
        print(key, row["samples"], row["engines"], flush=True)
        return key, row

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        result["cases"].update(pool.map(run, jobs()))
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    if args.compare:
        saved = json.loads((ROOT/HERE/"results.json").read_bytes())
        saved["tools"] = result["tools"]
        if args.quick:
            for row in saved["cases"].values():
                row["cost"] = {}
            for row in saved["unknown"]["designs"].values():
                row["hw"] = {}
        require(saved == result, "fixed-width evidence changed")


if __name__ == "__main__":
    main()
