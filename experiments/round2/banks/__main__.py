"""Cross-check bank expansion, state and runtime readout."""
import argparse
import json
from pathlib import Path

from . import ROOT
from .runner import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="skip synthesis and hardware replay")
    parser.add_argument("--json", type=Path, help="write the complete report")
    args = parser.parse_args()
    report = run(args.compiler.resolve(strict=True), args.quick, args.orc and args.orc.resolve(strict=True))
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"banks: {len(report['configs'])} configurations, {len(report['faults'])} faults, "
          f"{len(report['rejected'])} rejections, ORC {report['orc']}, hardware {report['hardware']}")


if __name__ == "__main__":
    main()
