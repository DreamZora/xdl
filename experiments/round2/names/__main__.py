"""Check keyword diagnostics and prototype policy choices on frozen cases."""
from argparse import ArgumentParser
import json
from pathlib import Path

from .runner import run


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--quick", action="store_true", help="omit four target and mapping checks")
    cli.add_argument("--json", type=Path)
    cli.add_argument("--check", action="store_true", help="compare archived results except compiler digest")
    args = cli.parse_args()
    report = run(args.compiler.resolve(strict=True), args.quick)
    if args.check:
        expected = json.loads(Path(__file__).with_name("results.json").read_text())
        current = json.loads(Path(__file__).with_name("channels-8c.json").read_text())
        expected.update(channels=current["channels"], compiler=report["compiler"], quick=args.quick)
        if args.quick:
            for row in expected["cases"].values():
                row["outputs"] = {}
        if expected != json.loads(json.dumps(report)):
            cli.error("results differ from the archived F17 cases or 8c channels")
    print("F17: 4 naming conflicts restored, 2 channels and their mixed bindings checked in Rust,",
          "no target checks" if args.quick else "9 names on 4 targets")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
