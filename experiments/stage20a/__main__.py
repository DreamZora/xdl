"""Run prototype comparisons or replay on the supplied native implementation."""
import argparse
import json
from pathlib import Path

from .compare import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", type=Path, required=True)
    parser.add_argument("--native", type=Path)
    parser.add_argument("--full", action="store_true", help="also synthesize and replay native designs")
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    if args.full and not args.native:
        parser.error("--full needs --native")
    result = run(args.old.resolve(strict=True),
                 args.native and args.native.resolve(strict=True), args.full)
    with args.json.open("x") as output:
        output.write(json.dumps(result, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
