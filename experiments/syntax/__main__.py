"""Elaborate a Xumi top and its explicit module libraries."""

import argparse
from pathlib import Path
import sys

from .frontend import compile_source
from .outputs import DIALECTS, TARGETS


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--lib", type=Path, action="append", default=[], metavar="FILE",
                     help="additional Xumi module (repeat for each source)")
    cli.add_argument("--emit", choices=(*TARGETS, "ir", "signature"), default="rtl",
                     help="SystemVerilog (rtl or sv, default), Verilog-2001 (v), "
                          "Yosys RTLIL (rtlil), structural cells (gates), or JSON IR / signature")
    cli.add_argument("--no-source-comments", dest="comments", action="store_false",
                     help="omit Xumi source locations from Verilog and SystemVerilog")
    cli.add_argument("--sim-rtl", action="store_true", help="allow simulation-only dual-edge RTL")
    cli.add_argument("-P", dest="params", metavar="NAME=VALUE", action="append", default=[])
    cli.add_argument("-o", "--output", type=Path)
    args = cli.parse_args()
    if args.emit not in DIALECTS and args.sim_rtl:
        cli.error("--sim-rtl only applies to RTL output")
    if args.emit not in DIALECTS and not args.comments:
        cli.error("--no-source-comments only applies to RTL output")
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
        if args.lib:
            from .project import Project
            build = Project().build_files(args.source, args.lib, params)
            if args.emit == "ir":
                code = build.ir()
            elif args.emit == "signature":
                code = build.signature()
            else:
                code = build.rtl(simulation=args.sim_rtl, target=args.emit, comments=args.comments)
        else:
            code = single(args, params)
        if args.output:
            args.output.write_text(code)
        else:
            sys.stdout.write(code)
    except (OSError, ValueError) as exc:
        prefix = "" if args.lib else f"{args.source}:"
        cli.exit(1, f"{prefix}{exc}\n")


def single(args, params):
    design = compile_source(args.source.read_text(), params)
    if args.emit == "ir":
        from .dump_ir import dump
        return dump(design, args.source)
    if args.emit == "signature":
        from .dump_ir import dump_signature
        return dump_signature(design.signature(), args.source)
    return design.rtl(simulation=args.sim_rtl, target=args.emit,
                      source=args.source, comments=args.comments)


if __name__ == "__main__":
    main()
