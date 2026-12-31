"""Export typed interfaces and generate ordinary Xumi from record declarations."""
import argparse
import json
from pathlib import Path
import sys

from . import Catalog
from .connect import Plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    public = actions.add_parser("export", help="show public fields, directions and origins as JSON")
    public.add_argument("catalog", type=Path)
    codec = actions.add_parser("codec", help="emit a combinational pack/unpack module")
    codec.add_argument("catalog", type=Path)
    codec.add_argument("record")
    for action, path, help_text in (
        ("connect", "template", "expand named slots and output checked Xumi"),
        ("check", "source", "audit an existing Xumi caller and report member origins"),
    ):
        cmd = actions.add_parser(action, help=help_text)
        cmd.add_argument("catalog", type=Path)
        cmd.add_argument("plan", type=Path)
        cmd.add_argument(path, type=Path)
        cmd.add_argument("--intent", type=Path, required=True, help="independent wiring contract")
        cmd.add_argument("--compiler", default="target/release/xumi")
        cmd.add_argument("--lib", type=Path, action="append", default=[])
        cmd.add_argument("--library", metavar="KEY=FILE", action="append", default=[])
        cmd.add_argument("-P", metavar="NAME=VALUE", action="append", default=[])
        cmd.add_argument("--image", metavar="NAME=FILE", action="append", default=[])
    args = parser.parse_args()
    try:
        catalog = Catalog(args.catalog)
        if args.action == "codec":
            print(catalog.codec(args.record), end="")
            return
        if args.action == "export":
            print(json.dumps(catalog.public(), indent=2))
            return
        plan = Plan(catalog, args.plan)
        project = dict(compiler=args.compiler, libs=args.lib, params=args.P, images=args.image,
                       libraries=args.library)
        if args.action == "connect":
            print(plan.connect(args.template, args.intent, **project), end="")
        else:
            print(json.dumps(plan.check(args.source, args.intent, **project), indent=2))
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError) as error:
        sys.exit(f"E_RECORD: {error}")


if __name__ == "__main__":
    main()
