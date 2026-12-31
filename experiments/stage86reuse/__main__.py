"""Measure both windows or replay their stored evidence without a compiler."""
import argparse
import gzip
import json
from pathlib import Path

from xumi_tools.coverage import require
from ..stage72 import encode
from ..stage86edits import sha, wire
from . import CHANGES, CPUS, PATCH
from .measure import measure
from .report import summarize


def verify(root, write=False, patch=PATCH):
    raw = [(root / f"cpu{cpu}.json.gz").read_bytes() for cpu in CPUS]
    report = summarize([json.loads(gzip.decompress(blob)) for blob in raw], patch)
    output = encode(dict(sha256=list(map(sha, raw)), **report))
    summary = root / "summary.json"
    if write:
        with summary.open("xb") as stream:
            stream.write(output)
    else:
        require(summary.read_bytes() == output, "summary mismatch")
    return report


def main(patch=PATCH, *, changes=CHANGES, preflight=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", nargs="?", type=Path, const=patch.parent/"results")
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--work", type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    if args.check and not any((args.compiler, args.work, args.out)):
        report = verify(args.check, patch=patch)
    elif not args.check and args.compiler and args.work and args.out:
        if preflight is not None:
            preflight()
        args.out.mkdir(parents=True)
        for cpu in CPUS:
            data = measure(args.compiler.resolve(), args.work.resolve(), cpu, patch, changes=changes)
            (args.out / f"cpu{cpu}.json.gz").write_bytes(gzip.compress(wire(data), mtime=0))
        report = verify(args.out, write=True, patch=patch)
    else:
        cli.error("use --check or provide --compiler, --work and --out")
    print("Reconstructed both windows. Expand trial:", report["passed"])


if __name__ == "__main__":
    main()
