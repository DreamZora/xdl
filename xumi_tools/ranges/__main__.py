"""JSON command line for the offline range checker."""

import argparse
import json
import sys
from pathlib import Path

from . import check, DEFAULT_LIMIT


def interval(value):
    lo, hi = value.split(":")
    return int(lo), int(hi)


def main():
    parser = argparse.ArgumentParser(description="Exhaust a bounded two-state Xumi expression domain.")
    parser.add_argument("ir", help="Xumi --emit ir JSON, or - for stdin")
    parser.add_argument("signal", help="top-level wire, driven output or register update")
    parser.add_argument("--bits", type=int, help="candidate width (defaults to original width)")
    parser.add_argument("--signed", action="store_true", help="interpret uint arithmetic as two's complement")
    parser.add_argument("--unsigned", action="append", default=[], metavar="NAME",
                        help="index this source domain by unsigned encodings")
    parser.add_argument("--assume", action="append", default=[], metavar="NAME=LO:HI",
                        help="restrict an input or old register value to this inclusive interval")
    parser.add_argument("--allowed", type=interval, metavar="LO:HI", help="narrow the legal result interval")
    parser.add_argument("--intentional-wrap", action="store_true", help="accept overflow at actual width")
    parser.add_argument("--round-even", metavar="NAME:SHIFT", help="check nearest even of NAME / 2**SHIFT")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="maximum combinations (%(default)s)")
    args = vars(parser.parse_args())
    try:
        path = args.pop("ir")
        graph = json.loads(sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8"))
        assume = {}
        for item in args.pop("assume"):
            name, value = item.split("=")
            if name in assume:
                raise ValueError(f"duplicate assumption for {name}")
            assume[name] = interval(value)
        if args["round_even"] is not None:
            name, shift = args["round_even"].split(":")
            args["round_even"] = (name, int(shift))
        report = check(graph, assume=assume, **args)
        print(json.dumps(report, sort_keys=True))
        return {"safe": 0, "intentional_wrap": 0, "counterexample": 1, "unknown": 3}[report["status"]]
    except (ValueError, TypeError, KeyError, IndexError, OSError, RecursionError) as exc:
        parser.error(f"E_RANGE_INPUT: {exc}")


if __name__ == "__main__":
    sys.exit(main())
