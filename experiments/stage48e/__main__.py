"""Verify width and address boundaries, then compare the two application pairs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT
from .runner import HERE, LIB, boundaries, jobs, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    parser.add_argument("--orc", type=Path, required=True)
    parser.add_argument("--library", type=Path, default=LIB)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    library = args.library.resolve(strict=True)
    tools = {key: getattr(args, key).resolve(strict=True) for key in ("compiler", "orc")}
    result = dict(tools={k: digest(v) for k, v in tools.items()},
                  errors=boundaries(tools["compiler"], library))

    def check(job):
        return run(job, library=library, quick=args.quick, **tools)

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        result["cases"] = dict(pool.map(check, jobs()))
    require(result["tools"] == {k: digest(v) for k, v in tools.items()}, "changed compiler")
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    if args.compare:
        saved = json.loads((HERE/"results.json").read_bytes())
        print("Different compiler build", result["tools"] != saved["tools"])
        saved["tools"] = result["tools"]
        if args.quick:
            for row in saved["cases"].values():
                row["cost"] = {}
        require(saved == result, "changed inputs, outputs, cost or diagnostic")


if __name__ == "__main__":
    main()
