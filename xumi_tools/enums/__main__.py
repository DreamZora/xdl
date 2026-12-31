"""Emit one decoder or verify both of its products against the declaration."""

import argparse
from pathlib import Path
import sys

from . import EnumError, generate, verify


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("spec", type=Path)
    cli.add_argument("--compact", action="store_true", help="fold equivalent cases for known codes")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--map", action="store_true", help="emit the source map instead of Xumi")
    mode.add_argument("--check", type=Path, nargs=2, metavar=("XUM", "MAP"))
    args = cli.parse_args()
    try:
        with args.spec.open("rb") as stream:
            raw = stream.read(65537)
        if args.check:
            xumi, trace = args.check
            verify(raw, xumi.read_bytes(), trace.read_bytes(), compact=args.compact)
        else:
            source, trace = generate(raw, compact=args.compact)
            sys.stdout.buffer.write(trace if args.map else source)
    except (OSError, EnumError) as error:
        cli.exit(1, f"{args.spec}: {error}\n")


if __name__ == "__main__":
    main()
