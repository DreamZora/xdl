"""Run from the repository root. Full mode needs Icarus and Yosys."""

import argparse
import json
from pathlib import Path

from . import edits
from .runner import suite


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--quick", action="store_true", help="skip external hardware tools")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    results = dict(topologies=suite(compiler, args.quick), edits=edits.run(compiler))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
