"""Collect clock and reset controls in the existing private, offline TD runner."""
from argparse import ArgumentParser
from pathlib import Path
import os

from ..tdhalves.__main__ import build
from .fixtures import TRAIN, TEST, source, fixture


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("td-root", "license-dir", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--group", choices=("first", "train", "test"), required=True)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep results outside TD")
    os.umask(0o077)
    args.out.mkdir()
    sites = ("x1y56",) if args.group != "test" else ("x3y54","x38y4")
    cases = TEST if args.group == "test" else (TRAIN[:1] if args.group == "first" else TRAIN[1:])
    for tile in sites:
        for z in range(4):
            site = tile+"z"+str(z)
            for mask in cases:
                folder = args.out / site / str(mask)
                if build(args, folder, source(z, mask), fixture(site), z >= 2):
                    return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
