"""Audit one mapped design and nextpnr's routed connectivity and timing report."""
import argparse
import json
from pathlib import Path
import sys

from . import assess


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("contract_path", metavar="CONTRACT", type=Path)
    for name in ("netlist", "routed", "report"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--model-root", type=Path, help="directory of the pinned model files")
    cli.add_argument("--receipt", type=Path, help="trusted JSON digest set from the build")
    cli.add_argument("--elaborate", action="store_true",
                     help="run Icarus and Yosys on trusted model files and netlist")
    args = cli.parse_args()
    try:
        result = assess(**vars(args))
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as e:
        print(f"E_COVERAGE: {e}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    return 0 if result["selected_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
