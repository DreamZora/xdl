"""Recheck the interaction between intent, coverage and actual observations."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .controls import baseline, setup
from .review import clocks, detectors, priority, width, wiring


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true")
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        work = Path(temp)
        run = setup(work, args.compiler.resolve(strict=True), args.static_orc)
        first = baseline(run, work)
        print(json.dumps(first))
        if not args.baseline:
            priority(run, work, first)
            width(run, work, first)
            clocks(run, work, first)
            wiring(run, work)
            detectors(run, work)
            print("Matched all selected and full decisions against independent controls.")


if __name__ == "__main__":
    main()
