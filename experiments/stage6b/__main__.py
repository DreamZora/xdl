"""Verify clock and reset events against independent expectations on all three paths."""

import argparse
import json
from pathlib import Path
import sys

from .runner import TARGETS, accept


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    report = accept(args.compiler.resolve())
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    if "error" in report:
        print(report["error"], file=sys.stderr)
    for row in report["results"]:
        if "error" in row:
            print(row, file=sys.stderr)
    for target in TARGETS:
        rows = [row for row in report["results"] if row["target"] == target]
        passed = sum(r["status"] == "ok" for r in rows)
        events = sum(r.get("events", 0) for r in rows)
        print(f"{target}: {passed}/{len(rows)} passed ({events} events)")
    return int(report["status"] != "ok")


if __name__ == "__main__":
    sys.exit(main())
