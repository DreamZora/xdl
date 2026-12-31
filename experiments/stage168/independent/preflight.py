"""Check the published task, permitted reference edits and a wrong phase reset."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.stage78lang.replay import require
from experiments.stage96.runner import session
from experiments.stage107.__main__ import expected, write_rows

from .oracle import workload

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "lib"
ARMS = ("library", "plain")


def source(arm, join):
    folder = submitted(HERE / "answers") / arm / "1" if join else HERE / arm
    return folder / "encoder.xum"


def request(arm, n):
    return dict(version=1, top="encoder.xum", params=dict(N=n),
                library_roots=[str(ROOT)] if arm == "library" else [])


def edits(arm):
    start = source(arm, False).read_text()
    if arm == "library":
        raw = "((arb.grant & tails) != 0)"
        solution = start.replace("last = tails", "last = tails ^ (tails & more)")
    else:
        raw = "((chosen & tails) != 0)"
        solution = start.replace("(chosen & tails) != 0", raw + " & ((chosen & more) == 0)")
    wrong = solution.replace("(tail ? 0 : d)", f"({raw} ? 0 : d)")
    return start, wrong, solution


def verify(work, exe, arm):
    public = workload(2, join=True, public=True)[2]
    require(public == list(map(json.loads, (HERE / "public.jsonl").read_text().splitlines())),
            "public inputs differ from the independent model")
    result = {}
    req = request(arm, 2)
    for name, text in zip(("start", "wrong", "reference"), edits(arm), strict=True):
        (work / req["top"]).write_text(text)
        requests = [req, dict(req, sim=str(HERE / "public.jsonl"))]
        traces = []
        if name != "wrong":
            for n in (2, 5):
                rows = workload(n, join=name == "reference")[2]
                write_rows(work, rows, f"{n}.jsonl")
                requests.append(dict(request(arm, n), sim=f"{n}.jsonl"))
                traces.append(expected(rows))
        build, example, *cases = session(work, exe, requests)
        require(build["ok"], build.get("diagnostic"))
        for trace, case in zip(traces, cases, strict=True):
            require(case["ok"] and case["trace"] == trace, case.get("diagnostic"))
        if name == "reference":
            require(example["ok"] and example["trace"] == expected(public), example.get("diagnostic"))
            result[name] = len(public)
        else:
            require(example["diagnostic"]["code"] == "E_MISMATCH", example.get("diagnostic"))
            event = example["diagnostic"]["event"]
            result[name] = [event[k] for k in ("index", "phase", "signal", "expected", "actual")]
    require(result == dict(start=[2, "before", "accepted", 1, 0],
                           wrong=[2, "after", "levels", 7, 8], reference=8), result)
    return result


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        for arm in ARMS:
            print(arm, verify(Path(tmp), Path(sys.argv[1]).resolve(strict=True), arm))
