"""Verify the full RAM playback matrix, including expected failures."""
import argparse
import json
from pathlib import Path

from .system import HERE

EXPECTED = {
    "icarus-bank": [31, 52, 31, "x", 78],
    "icarus-collapsed": [31, 52, 31, "x", 78],
    "icarus-no-pulse": [31, 52, 31, "x", 78],
    "icarus-fpga": [31, 52, 31, 78, 78],
    "icarus-xdl": [31, 52, 31, 52, 78],
    "timed-bank": [31, 52, 31, 0, 78],
    "timed-no-1ps": [31, 52, 31, 0, 78],
    "timed-no-10ps": [31, 52, 31, 0, 78],
    "timed-no-pulse": [52, 31, 52, 78, 78],
    "timed-collapsed": [52, 31, 0, 78, 78],
    "notiming-bank": [52, 31, 0, 78, 78],
}
EARLY = {"timed-no-pulse", "timed-collapsed", "notiming-bank"}
INPUTS = "d1efb58639e823a74cf34f129178da314d3fc9a7410f70a4e2fb92ecc09ef808"


def validate(matrix):
    if matrix.keys() != EXPECTED.keys():
        raise ValueError("incomplete matrix")
    for name, values in EXPECTED.items():
        errors = 58328 if name in EARLY else 0
        want = dict(short=values, read_errors=errors, different_from_default=58328-errors,
                    reads=58464, requests=78660, inputs=INPUTS)
        if matrix[name] != want:
            raise ValueError(f"unexpected {name}: {matrix[name]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?")
    args = parser.parse_args()
    if args.root:
        matrix = {name: json.loads((args.root / name / "results.json").read_text()) for name in EXPECTED}
        validate(matrix)
        (args.root / "replay.json").write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n")
    else:
        validate(json.loads((HERE / "replay.json").read_text()))
    print(f"{len(EXPECTED)} RAM playback cases verified")


if __name__ == "__main__":
    main()
