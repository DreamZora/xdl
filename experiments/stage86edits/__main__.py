"""Capture a new baseline or replay the frozen 101 paired rounds."""
import argparse
import gzip
import json
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project import digest
from . import FORMAL, wire
from .measure import measure
from .report import summarize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path)
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--rounds", type=int, default=FORMAL)
    args = parser.parse_args()
    if not 1 <= args.rounds <= FORMAL:
        parser.error(f"rounds must be in 1..{FORMAL}")
    if args.check:
        if args.compiler or args.cpu is not None or args.out or args.rounds != FORMAL:
            parser.error("--check takes a full baseline alone")
        root = args.check
    else:
        if not args.compiler or args.cpu is None or not args.out:
            parser.error("need --compiler, --cpu and --out")
        root = args.out
        root.mkdir(parents=True)
        data = measure(args.compiler.resolve(strict=True), args.cpu, args.rounds)
        (root/"samples.json.gz").write_bytes(gzip.compress(wire(data), mtime=0))
    path = root/"samples.json.gz"
    data = json.loads(gzip.decompress(path.read_bytes()))
    stats = summarize(data, args.rounds)
    text = json.dumps(dict(sha256=digest(path), results=stats), indent=2, sort_keys=True) + "\n"
    if args.check:
        require((root/"summary.json").read_text() == text, "summary mismatch")
    else:
        (root/"summary.json").write_text(text)
    print(f'{args.rounds} rounds per system, {sum(len(s["rows"]) for s in data["systems"].values())} V1 responses')


if __name__ == "__main__":
    main()
