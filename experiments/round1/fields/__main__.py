"""Exercise explicit, library and ranked updates, then replay single faults."""
from argparse import ArgumentParser
from pathlib import Path
import json

from .cases import TRIALS
from .check import check


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--orc", type=Path)
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binaries = dict(interpreter=args.compiler.resolve(strict=True))
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)
    report = {}
    for trial in TRIALS:
        data = report[trial.top] = check(trial, binaries, args.quick)
        print(trial.top, data["samples"], "faults", len(data["faults"]), flush=True)
        if not args.quick:
            for k in ("explicit", "ranked"):
                print(k, [(t, r["cells"], r["flops"]) for t, r in data[k]["hardware"].items()])
    if args.json:
        if args.json.resolve() in binaries.values():
            cli.error("choose a separate report path")
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
