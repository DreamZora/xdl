"""Rebuild the 53b soft multiplication placement trial or audit its archived evidence."""
import argparse
import gzip
import json
from pathlib import Path

from .build import run_all
from .check import files, load, verify
from ..rtl_map.audit import require


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--compiler", type=Path)
    cli.add_argument("--out", type=Path, help="write a fresh archive instead of comparing")
    cli.add_argument("--jobs", type=int, choices=range(1, 13), default=6)
    args = cli.parse_args()
    if args.check:
        if args.out:
            cli.error("--out needs --compiler")
        data, _ = load()
        print(len(data["mappings"]), "mappings,", len(data["routes"]), "placements checked")
        return
    data, reports = run_all(args.compiler.resolve(strict=True), args.jobs)
    data["files"] = files()
    verify(data, reports)
    if args.out:
        args.out.mkdir(parents=True)
        (args.out/"results.json").write_text(json.dumps(data, sort_keys=True, indent=2)+"\n")
        raw = json.dumps(reports, sort_keys=True, separators=(",", ":")).encode()
        (args.out/"reports.json.gz").write_bytes(gzip.compress(raw, mtime=0))
    else:
        prior, records = load()
        prior["tools"]["xumi"] = data["tools"]["xumi"]
        require(prior == data and records == reports, "changed placement evidence")


if __name__ == "__main__":
    main()
