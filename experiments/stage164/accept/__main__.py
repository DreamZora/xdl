"""Recheck the interaction between intent, coverage and actual observations."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .controls import baseline, setup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        work = Path(temp)
        run = setup(work, args.compiler.resolve(strict=True), args.static_orc)
        print(json.dumps(baseline(run, work)))


if __name__ == "__main__":
    main()
