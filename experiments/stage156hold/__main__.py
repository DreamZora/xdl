"""Recheck the sealed designs outside the user's working tree."""
from argparse import ArgumentParser
import json
from pathlib import Path

from experiments.stage96.runner import equal
from .checks import score
from .oracle import HERE, TASKS


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--starting", action="store_true")
    parser.add_argument("--orc", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    if args.starting:
        result = {task: score(exe, task, HERE/task, upgraded=False, orc=args.orc)
                  for task in TASKS}
        equal(result, json.loads((HERE/"baseline.json").read_text()), "baseline")
        print("Verified both original projects, three widths each, 1,542 samples.")
    else:
        parser.error("choose --starting for the original hardware")


if __name__ == "__main__":
    main()
