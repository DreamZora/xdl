"""Emit one decoder or verify both of its products against the declaration."""

import argparse
from pathlib import Path
import sys

from . import EnumError, generate, verify


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("spec", type=Path)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--map", action="store_true", help="emit the source map instead of XDL")
    mode.add_argument("--check", type=Path, nargs=2, metavar=("XDL", "MAP"))
    args = cli.parse_args()
    try:
        with args.spec.open("rb") as stream:
            raw = stream.read(65537)
        if args.check:
            xdl, trace = args.check
            verify(raw, xdl.read_bytes(), trace.read_bytes())
        else:
            source, trace = generate(raw)
            sys.stdout.buffer.write(trace if args.map else source)
    except (OSError, EnumError) as error:
        cli.exit(1, f"{args.spec}: {error}\n")


if __name__ == "__main__":
    main()
