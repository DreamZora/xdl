"""Read the same symbols through a reusable filter and a framed width adapter."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage6a.oracle import vectors_text
from experiments.stage78lang import require
from ..__main__ import FAULTS, HERE, check
from ..oracle import project


def replay(exe, root):
    recorded = json.loads((HERE / "results.json").read_text())
    results = {}
    for params in [(3, 7, 2), (3, 7, 1), (1, 8, 2), (6, 3, 3)]:
        case, _ = project(*params)
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "input.jsonl").write_text(vectors_text(case))
            row = results[case.key] = dict(samples=len(case.vectors))
            if params == (3, 7, 2):
                row["faults"] = {}
                for name in ("lost_tail", "ignore_stop", "no_withdrawal"):
                    check(work, exe, case, root, FAULTS[name], links=True)
                    row["faults"][name] = FAULTS[name][-1]
            row["cost"] = check(work, exe, case, root, links=True)
            require(recorded[case.key]["current"] == row["cost"], row)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE.parent / "lib")
    args = parser.parse_args()
    print(json.dumps(replay(args.compiler.resolve(strict=True), args.library_root.resolve(strict=True)), indent=2))
