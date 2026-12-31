"""Collect one interleaved window or verify all samples in an existing window."""
import argparse
import gzip
import json
from pathlib import Path

from xumi_tools.coverage import require
from ..stage72 import encode
from ..stage86edits import FORMAL, sha, wire
from .measure import measure
from .report import summarize


def verify(root, rounds=FORMAL, write=False):
    raw = (root / "samples.json.gz").read_bytes()
    data = json.loads(gzip.decompress(raw))
    report = encode(dict(sha256=sha(raw), host=data["host"], results=summarize(data, rounds)))
    path = root / "summary.json"
    if write:
        with path.open("xb") as f:
            f.write(report)
    else:
        require(path.read_bytes() == report, "changed summary")
    return data


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", type=Path)
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--probe", type=Path)
    cli.add_argument("--cpu", type=int)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--rounds", type=int, default=FORMAL)
    args = cli.parse_args()
    if args.check:
        if args.compiler or args.probe or args.cpu is not None or args.out or args.rounds != FORMAL:
            cli.error("--check requires a complete window alone")
        data = verify(args.check)
    else:
        if not args.compiler or not args.probe or args.cpu is None or not args.out:
            cli.error("need --compiler, --probe, --cpu and --out")
        if not 1 <= args.rounds <= FORMAL:
            cli.error(f"rounds must be in 1..{FORMAL}")
        args.out.mkdir(parents=True)
        data = measure(args.compiler.resolve(strict=True), args.probe.resolve(strict=True),
                       args.cpu, args.rounds)
        (args.out / "samples.json.gz").write_bytes(gzip.compress(wire(data), mtime=0))
        verify(args.out, args.rounds, write=True)
    print(f'{args.rounds} rounds, {sum(len(s["rows"]) for s in data["systems"].values())} replies')


if __name__ == "__main__":
    main()
