"""Rebuild the frozen RC project usage inventory without editing the source tree."""

import argparse
import json
from pathlib import Path

from . import HERE, collect, metrics, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument("--json", type=Path, help="new file")
    output.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    data = collect(args.compiler.resolve(strict=True))
    if args.compare:
        require(data == json.loads((HERE/"results.json").read_bytes()), "usage inventory changed")
    else:
        with args.json.open("x") as file:
            json.dump(data, file, sort_keys=True, indent=2)
            file.write("\n")
    print(data["files"], "source files,", len(data["projects"]), "migration builds")
    print("trial API, project sites, direct instances, examples, trials, internal")
    for row in metrics(data):
        print(*row)


if __name__ == "__main__":
    main()
