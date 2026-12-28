"""Run or verify a same-CPU V1 edit comparison."""
import argparse
from pathlib import Path

from . import FORMAL
from .measure import run
from .report import check, write


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("compiler", "candidate", "out", "check"):
        parser.add_argument("--"+name, type=Path)
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--rounds", type=int)
    args = parser.parse_args()
    measure = (args.compiler, args.candidate, args.cpu, args.out)
    if args.check:
        if any(v is not None for v in (*measure, args.rounds)):
            parser.error("--check reads an archive and accepts no measurement options")
        result = check(args.check)
    else:
        if None in measure:
            parser.error("supply --compiler, --candidate, --cpu and --out")
        rounds = FORMAL if args.rounds is None else args.rounds
        if not 1 <= rounds <= FORMAL:
            parser.error(f"expected 1..{FORMAL} rounds")
        args.out.mkdir(parents=True)
        binaries = dict(reference=args.compiler.resolve(strict=True), candidate=args.candidate.resolve(strict=True))
        write(args.out, run(binaries, rounds, args.cpu, args.out))
        result = check(args.out)
    label = "complete" if result["complete"] else "smoke only"
    print(f"{label}: {result['rounds']} pairs, {result['edits']} consecutive edits per binary")
    for key, row in sorted(result["cases"].items()):
        print(key, *(row[v]["response_ns"]["p50"] for v in ("reference", "candidate")), "ns p50")


if __name__ == "__main__":
    main()
