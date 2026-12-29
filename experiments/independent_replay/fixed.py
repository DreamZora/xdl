"""Run exactly three independent blocks after the JSONL flush correction."""
from argparse import ArgumentParser
from pathlib import Path

from .__main__ import run
from .report import BLOCKS

if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for key in ("root", "base", "release", "jit"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    args.root.mkdir()
    for name in BLOCKS:
        run(args.root / name, args.base.resolve(), args.release.resolve(), args.jit.resolve(), False)
