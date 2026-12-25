"""Check the buffered UART in the Rust interpreter, both RTL modes and a warm session."""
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
    if args.json and args.json.exists() and args.json.samefile(args.compiler):
        cli.error("output would overwrite compiler")
    report = accept(args.compiler)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    if "error" in report:
        print(report["error"], file=sys.stderr)
        return 1
    for row in report["results"]:
        if "error" in row:
            print(row, file=sys.stderr)
    for target in TARGETS:
        rows = [r for r in report["results"] if r["target"] == target]
        passed = [r for r in rows if r["status"] == "ok"]
        samples = sum(r["samples"] for r in passed if r["case"] != "fault")
        print(f"{target}: {len(passed)}/{len(rows)} passed ({samples} clean samples)")
        for row in passed:
            if "first_error" in row:
                print("  detected", row["first_error"])
    session = report["results"][-1]
    print(f"session: {session['status']} ({session.get('cold_comparisons', 0)} comparisons)")
    return int(report["status"] != "ok")


if __name__ == "__main__":
    sys.exit(main())
