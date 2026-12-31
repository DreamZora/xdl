"""Run all four R8 outputs through the two-clock pin-level testbench."""

import argparse
import json
from pathlib import Path

from .runner import verify


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--jobs", type=int, default=1)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.jobs < 1 or args.json and args.json.resolve() == compiler:
        cli.error("expected positive job count and a separate report destination")
    report = verify(compiler, args.jobs)
    print(json.dumps(report["observed"], sort_keys=True))
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
