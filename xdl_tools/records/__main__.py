"""Export typed interfaces and generate ordinary XDL from record declarations."""
import argparse
import json
from pathlib import Path
import sys

from . import Catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    public = actions.add_parser("export", help="show public fields, directions and origins as JSON")
    public.add_argument("catalog", type=Path)
    codec = actions.add_parser("codec", help="emit a combinational pack/unpack module")
    codec.add_argument("catalog", type=Path)
    codec.add_argument("record")
    args = parser.parse_args()
    try:
        catalog = Catalog(args.catalog)
        if args.action == "codec":
            print(catalog.codec(args.record), end="")
            return
        print(json.dumps(catalog.public(), indent=2))
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError) as error:
        sys.exit(f"E_RECORD: {error}")


if __name__ == "__main__":
    main()
