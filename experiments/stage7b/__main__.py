"""Validate the Rust hierarchy, board budgets and session rebinding on Pair."""

import argparse
import json
from pathlib import Path
import sys

from .runner import accept


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    if args.json and args.json.exists() and args.json.samefile(args.compiler):
        cli.error("output would overwrite compiler")
    report = accept(args.compiler.resolve())
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    if "error" in report:
        print(report["error"], file=sys.stderr)
    for row in report["results"]:
        if "error" in row:
            print(row, file=sys.stderr)
    *cases, session = report["results"]
    passed = sum(r["status"] == "ok" for r in cases)
    print(f"L0: {passed}/{len(cases)} passed")
    print(f"session: {session['status']} ({session.get('cold_comparisons', 0)} comparisons)")
    return int(report["status"] != "ok")


if __name__ == "__main__":
    sys.exit(main())
