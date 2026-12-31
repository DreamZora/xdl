"""Check Xumi connections or emit a combinational named-field layout."""
import argparse
import json
from pathlib import Path
import sys

from . import generate, read_contract, require
from .check import exports, verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    layout = actions.add_parser("layout", help="write a plain Xumi module to stdout")
    layout.add_argument("contract", type=Path)
    layout.add_argument("name", help="name in the layouts object")
    check = actions.add_parser("check", help="compile and check a project, report JSON on stdout")
    check.add_argument("contract", type=Path)
    check.add_argument("top", type=Path)
    check.add_argument("--compiler", default="target/release/xumi")
    check.add_argument("--lib", type=Path, action="append", default=[])
    check.add_argument("--library", metavar="KEY=FILE", action="append", default=[])
    check.add_argument("--library-root", type=Path, metavar="DIR", action="append", default=[],
                       help="explicit library directory, repeat for dependencies")
    check.add_argument("-P", metavar="NAME=VALUE", action="append", default=[])
    check.add_argument("--image", metavar="NAME=FILE", action="append", default=[])
    args = parser.parse_args()
    try:
        spec, layouts = read_contract(args.contract)
        if args.action == "layout":
            require(args.name in layouts, "layouts", f"unknown layout {args.name}")
            print(generate(args.name, layouts[args.name]), end="")
        else:
            notices = []
            ir, mapping = exports(args.compiler, args.top, args.lib, args.P, args.image,
                                  libraries=args.library, library_roots=args.library_root,
                                  notices=notices)
            report = verify(spec, layouts, ir, mapping)
            for line in notices:
                print(line, file=sys.stderr)
            print(json.dumps(dict(contract=str(args.contract), **report), indent=2))
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError) as error:
        sys.exit(f"E_WIRING: {args.contract}: {error}")


if __name__ == "__main__":
    main()
