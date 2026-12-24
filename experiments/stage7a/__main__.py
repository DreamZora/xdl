"""Check Rust 7a hierarchy on the CLI, in a session, in Icarus and in Yosys."""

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
        samples = sum(r.get("samples", 0) for r in rows)
        edges = sum(r.get("bank_edges", 0) for r in rows)
        print(f"{target}: {passed}/{len(rows)} passed (Pair {samples} samples, Bank {edges} edges)")
    row = next(row for row in report["results"] if row["target"] == "session")
    print(f"session: {row['status']} ({row.get('cold_comparisons', 0)} comparisons,"
          f" rebuilt {row.get('rebuilt_counts', [])})")
    return int(report["status"] != "ok")


if __name__ == "__main__":
    sys.exit(main())
