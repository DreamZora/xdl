"""Compare locally declared and caller-constrained arithmetic bounds."""
import argparse
import json
from pathlib import Path

from ...syntax.verify_rtl import ROOT
from .runner import run
from .timing import measure


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    cli.add_argument("--orc", type=Path, help="also check supported implicit-edge ORC paths")
    cli.add_argument("--quick", action="store_true", help="use shorter host and interpreter checks")
    cli.add_argument("--json", type=Path, help="write deterministic inference and replay results")
    cli.add_argument("--cost", type=Path, help="separate paired samples for the in-process report")
    args = cli.parse_args()
    result, raw = run(args.compiler.resolve(strict=True), args.quick,
                      args.orc.resolve(strict=True) if args.orc else None)
    if args.cost:
        samples = measure(raw, result["diagnoses"], 3 if args.quick else 101)
        args.cost.write_text(json.dumps(samples, indent=2, sort_keys=True)+"\n")
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    for name, record in result["diagnoses"].items():
        site = record["site"]
        print(f"{site['file']}:{site['line']}:{site['column']} {name} {record['status']} "
              f"{record.get('bound', record.get('reason'))} {record.get('witness', '')}".rstrip())
    print(f"FixedPipe nearest {result['nearest_points']} points. Replays {result['replays']}")


if __name__ == "__main__":
    main()
