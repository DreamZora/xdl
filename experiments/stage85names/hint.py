"""Inspect a trusted set of standalone files. Print a review, never apply edits."""
import argparse
import json
from pathlib import Path

from . import check, hint


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("top", type=Path)
    cli.add_argument("--lib", action="append", type=Path, default=[])
    args = cli.parse_args()
    paths = [args.top, *args.lib]
    check(len({p.name for p in paths}) == len(paths), "repeated basename")
    files = {p.name: p.read_bytes().decode() for p in paths}
    result = hint(args.compiler, args.top.name, files)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    return 1 if result["first"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
