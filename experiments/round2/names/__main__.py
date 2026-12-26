"""Check keyword diagnostics and prototype policy choices on frozen cases."""
from argparse import ArgumentParser
import json
from pathlib import Path

from .runner import run


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    cli.add_argument("--quick", action="store_true", help="omit four target and mapping checks")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    report = run(args.compiler.resolve(strict=True), args.quick)
    print("F17: 4 Rust rejections, 4 exact source restorations, 2 prototype channel designs,",
          "no target checks" if args.quick else "9 names on 4 targets")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
