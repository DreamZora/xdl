"""Reproduce all analyses or replay archived evidence with only the standard library."""
import argparse
import json
from pathlib import Path

from . import HERE, run, speed
from .archive import check, read


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--libs", type=Path)
    ap.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    ap.add_argument("--out", type=Path, default=Path("target/targets7"))
    ap.add_argument("--check", type=Path, nargs="?", const=HERE/"evidence")
    args = ap.parse_args()
    if args.check is None:
        if args.libs is None:
            ap.error("--libs is required for measurement")
        run.measure(args.compiler.resolve(), args.libs.resolve(), args.out, 7, 101)
        speed.measure(args.compiler.resolve(), args.out, 7)
    summary = check(*read(args.check or args.out))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
