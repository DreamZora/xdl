"""Reload independent user controls under the shared TD session lock."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ...td.reports import require
from .options import run


def main():
    parser = ArgumentParser(description=__doc__)
    for field in ("td-root", "license-dir", "out", "inputs"):
        parser.add_argument("--"+field, type=Path, required=True)
    parser.add_argument("group", choices=("simple", "serial", "hand"))
    args = parser.parse_args()
    require(os.sched_getaffinity(0) == {3}, "pin to CPU 3")
    require(not any(args.out.resolve().is_relative_to(d.resolve()) for d in
                    (args.inputs, args.license_dir, args.td_root)), "separate output required")
    files = sorted(args.inputs.glob(args.group+"_*.pnl"))
    require(files, "provide predeclared inputs")
    os.umask(0o077)
    args.out.mkdir()
    failed = 0
    for file in files:
        args.design = file.stem
        failed += int(bool(run(args, file.stem, "")))
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
