"""Elaborate one XDL experiment module to SystemVerilog."""

import argparse
from pathlib import Path
import sys

from .frontend import compile_source


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--sim-rtl", action="store_true", help="allow simulation-only dual-edge RTL")
    cli.add_argument("-P", dest="params", metavar="NAME=VALUE", action="append", default=[])
    cli.add_argument("-o", "--output", type=Path)
    args = cli.parse_args()
    params = {}
    for item in args.params:
        name, _, raw = item.partition("=")
        if not name or name in params:
            cli.error(f"invalid or duplicate parameter {name!r}")
        try:
            params[name] = int(raw)
        except ValueError:
            cli.error(f"expected NAME=INTEGER, got {item!r}")
    try:
        code = compile_source(args.source.read_text(), params).rtl(simulation=args.sim_rtl)
        if args.output:
            args.output.write_text(code)
        else:
            sys.stdout.write(code)
    except (OSError, ValueError) as exc:
        cli.exit(1, f"{args.source}:{exc}\n")


if __name__ == "__main__":
    main()
