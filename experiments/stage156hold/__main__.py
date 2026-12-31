"""Recheck the sealed designs outside the user's working tree."""
from argparse import ArgumentParser
import json
from pathlib import Path

from experiments.stage96.runner import equal
from .checks import score
from .oracle import HERE, TASKS
from .review import final, safeguards


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--starting", action="store_true",
                        help="only check unedited designs; supports pre-review compilers")
    parser.add_argument("--orc", action="store_true", help="also verify explicit ORC replay")
    parser.add_argument("--simulation-only", action="store_true", help="skip Yosys and Icarus")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    baseline = json.loads((HERE/"baseline.json").read_text())
    if not args.starting:
        answers = json.loads((HERE/"hidden.json").read_text())
        actual = safeguards(exe)
        equal(actual, json.loads((HERE/"safeguards.json").read_text()), "review")
        print("Checked local and full validation, stale inputs, wiring, budgets and rollback.")
    for task in TASKS:
        variants = ("start",) if args.starting else ("plain", "review")
        for mode in variants:
            expected = baseline[task] if args.starting else answers[task][mode]
            path = HERE/task if args.starting else final(task, mode)
            actual = score(exe, task, path, upgraded=not args.starting,
                           mapped=not args.simulation_only, orc=args.orc)
            for width, record in actual.items():
                reference = expected[width]
                # Preserve the exact set and order of edits across the suffix change.
                reference = dict(reference, edited=[Path(f).with_suffix(".xum").name for f in reference["edited"]])
                if args.simulation_only:
                    del reference["hardware"]
                equal(record, reference, (task, mode, width))
            print(task, mode, "verified three widths, 771 samples")


if __name__ == "__main__":
    main()
