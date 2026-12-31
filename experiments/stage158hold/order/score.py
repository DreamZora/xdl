"""Replay archived gauge edits without access to the reference implementation at run time."""
import argparse
import json
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.stage78lang import require
from experiments.stage96.runner import equal
from experiments.stage107.__main__ import expected
from experiments.stage140mathhold.__main__ import session
from .__main__ import HERE, LEAF, TOP, evaluate, isolated_run
from .oracle import CONFIGS, rows


def review(arm, draft):
    src = (HERE / arm / TOP).read_text().splitlines()
    changes = [action for action in SequenceMatcher(None, src, draft.splitlines(), autojunk=False).get_opcodes()
               if action[0] != "equal"]
    gauge = src.index("        drive gauge = best")
    expected_edits = [("replace", gauge, gauge + 1)]
    if arm == "explicit":
        insert = next(index for index, line in enumerate(src) if line.strip().startswith("next "))
        expected_edits.insert(0, ("insert", insert, insert))
    equal([c[:3] for c in changes], expected_edits, arm)
    added = sum(end - start for _, _, _, start, end in changes)
    return dict(regions=len(changes), added=added, removed=1)


def check(args, arm, record, work):
    folder = submitted(HERE / "answers") / arm
    require(record["start"] < record["saved1"] < record["end1"] < record["start"] + 900_000_000_000,
            record)
    equal(record["exit1"], 0, arm)
    public = list(rows(*CONFIGS[0], True))[:7]
    equal([json.loads(r) for r in (folder / "out1").read_text().splitlines()], expected(public), arm)
    draft = (folder / "draft1.xum").read_text()
    delta = review(arm, draft)
    (work / LEAF).write_bytes((HERE / LEAF).read_bytes())
    run = isolated_run(args.compiler, work)
    results, req, cold = evaluate(work, run, args, draft, True, not args.simulation_only)
    # Load exactly the same answer without writing through to the starting source.
    (work / TOP).write_bytes((HERE / arm / TOP).read_bytes())
    overlay = dict(req, overlays={"/case/sensor.xum": draft})
    first, changed, undo = session(run, [req, overlay, req], 1)
    equal(first["diagnostic"], undo["diagnostic"], "rollback")
    equal(first["diagnostic"]["code"], "E_MISMATCH", arm)
    equal(changed["trace"], cold["trace"], arm)
    require(changed["artifacts"] == cold["artifacts"], "draft vs. clean build")
    return dict(delta=delta, cases=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--engine", choices=["interpreter", "orc"], default="interpreter")
    parser.add_argument("--simulation-only", action="store_true")
    args = parser.parse_args()
    args.compiler = args.compiler.resolve(strict=True)
    answers = json.loads((submitted(HERE / "answers") / "attempts.json").read_text())
    report = {}
    for arm in ("explicit", "interleaved"):
        with TemporaryDirectory() as tmp:
            report[arm] = check(args, arm, answers[arm], Path(tmp))
    equal(report["explicit"]["cases"], report["interleaved"]["cases"], "hardware delta by arm")
    print(json.dumps({"delta": {k: v["delta"] for k, v in report.items()},
                      "both": report["explicit"]["cases"]}, indent=2))
