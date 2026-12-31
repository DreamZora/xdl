"""Export the 8b storage vectors or cross-check them with the Python compiler and Icarus."""

import argparse
from collections import Counter
from pathlib import Path

from .oracle import Case, cases, export
from .rtl import verify

# mode, depth, source edit and first mismatch (sample, phase, port, expected, observed).
FAULTS = {
    "collision": ("read_old", 3, "read_old", "read_new",
                  (3, "after", "q", "xxxxxxxx", "x1x1x1x1")),
    "mask": ("read_new", 3, "we, mask)", "we)",
             (3, "after", "q", "x1x1x1x1", "11111111")),
    "hold": ("read_old", 3, "raddr, re)", "raddr, re | !re)",
             (6, "after", "q", "x1x1x1x1", "00000001")),
    "alias": ("read_now", 3, "cells, raddr)", "cells, raddr == D ? 0 : raddr)",
              (15, "before", "q", "00000000", "00000001")),
    "reset": ("read_now", 3, "reset high(rst)", "reset low(rst)",
              (1, "after", "q", "xxxxxxxx", "11111111")),
    "full": ("fifo", 1, "(count != D) | ready_out", "count != D",
             (2, "after", "ready_in", "1", "0")),
    "bypass": ("fifo", 1, "valid ? front : 0",
               "(valid & ready_out & push) ? data_in : (valid ? front : 0)",
               (38, "before", "data_out", "00000011", "00000100")),
    "wrap": ("fifo", 3, "head == D - 1", "head == D",
             (25, "after", "data_out", "00000101", "00000000")),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="write per-case Xumi, params and traces here")
    parser.add_argument("--rtl", action="store_true", help="verify both Python RTL targets and faults")
    args = parser.parse_args()
    if not (args.export or args.rtl):
        parser.error("select --export DIRECTORY or --rtl")
    configs, samples = Counter(), Counter()
    for case in cases():
        rows = case.rows()
        if args.export:
            export(args.export, case, rows)
        if args.rtl:
            verify(case, rows, case.source())
        configs[case.top] += 1
        samples[case.top] += len(rows)
    for top in configs:
        print(f"{top}: {configs[top]} configurations, {samples[top]} samples")
    if args.rtl:
        for name, (mode, depth, old, new, diff) in FAULTS.items():
            case = Case(mode, 8, depth)
            source = case.source()
            if source.count(old) != 1:
                raise ValueError(f"{name}: missing or ambiguous mutation {old}")
            verify(case, case.rows(), source.replace(old, new), diff)
            print(name, *diff)
        print("Python SV & Verilog-2001 passed, including all first differences")


if __name__ == "__main__":
    main()
