"""Check L0 primary clocks, diagnostics and unchanged hardware on one Xumi binary."""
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
    report = accept(args.compiler.resolve())
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    if "error" in report:
        print(report["error"], file=sys.stderr)
    rows = report["results"]
    for row in rows:
        if "error" in row:
            print(row, file=sys.stderr)
    passed = sum(row["status"] == "ok" for row in rows)
    print(f"L0: {passed}/{len(rows)} passed")
    return int(report["status"] != "ok")


if __name__ == "__main__":
    sys.exit(main())
