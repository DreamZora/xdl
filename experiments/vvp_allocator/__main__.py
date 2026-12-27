"""Compare original v12 and ordinary C++ storage for generic events on N4b."""
from argparse import ArgumentParser
import json
from pathlib import Path

from .build import build
from .replay import baseline, controls, pair
from .report import check, collect


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, required=True, help="trusted pinned v12 source archive")
    cli.add_argument("--frozen", type=Path, required=True)
    cli.add_argument("--work", type=Path, required=True, help="new local directory")
    cli.add_argument("--jobs", type=int, default=8)
    args = cli.parse_args()
    if args.jobs < 1:
        cli.error("use a positive worker count")
    folder = args.frozen.resolve(strict=True)
    work = args.work.resolve()
    baseline(folder)
    build(args.source.resolve(strict=True), work, args.jobs)
    controls(folder, work)
    pair(folder, work, "full", verbose=True)
    report = collect(work, folder)
    check(report)
    path = work/"results.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    print("checked both four-state runs, 10,746 samples each", path)


if __name__ == "__main__":
    main()
