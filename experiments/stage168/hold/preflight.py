"""Recreate the sealed reference changes and the compilable public counterexample."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage96.runner import session
from experiments.stage107.__main__ import expected, write_rows

from .oracle import workload

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "lib"
ARMS = ("plain", "library")


def request(arm, n):
    return dict(version=1, top="scanner.xum", params=dict(N=n),
                library_roots=[str(ROOT)] if arm == "library" else [])


def reference(src, arm):
    if arm == "plain":
        src = src.replace("choice & tails", "choice & (tails | marks)")
    else:
        src = src.replace("last = tails", "last = tails | marks")
    return (src.replace("!ending | room", "!ending | room | flag")
            .replace("run & ending", "run & ending & !flag"))


def verify(work, exe, arm):
    cmd = request(arm, 3)
    src = (HERE / arm / "scanner.xum").read_text()
    solution = reference(src, arm)
    bad = solution.replace("!ending | room | flag", "!ending | room")
    public = workload(3, cancel=True, public=True)[2]
    require(public == list(map(json.loads, (HERE / "public.jsonl").read_text().splitlines())),
            "stale public vectors")
    result = {}
    for name, text in (("start", src), ("wrong", bad), ("reference", solution)):
        (work / cmd["top"]).write_text(text)
        requests = [cmd, dict(cmd, sim=str(HERE / "public.jsonl"))]
        tests = {}
        if name != "wrong":
            for n in (3, 5):
                rows = workload(n, cancel=name == "reference")[2]
                write_rows(work, rows, f"{n}.jsonl")
                requests.append(dict(request(arm, n), sim=f"{n}.jsonl"))
                tests[n] = expected(rows)
        build, example, *cases = session(work, exe, requests)
        require(build["ok"], build.get("diagnostic"))
        for trace, case in zip(tests.values(), cases, strict=True):
            require(case["ok"] and case["trace"] == trace, case.get("diagnostic"))
        if name == "reference":
            require(example["ok"] and example["trace"] == expected(public), arm)
            result[name] = len(public)
        else:
            require(example["diagnostic"]["code"] == "E_MISMATCH", example.get("diagnostic"))
            event = example["diagnostic"]["event"]
            result[name] = [event[k] for k in ("index", "phase", "signal", "expected", "actual")]
    return result


if __name__ == "__main__":
    import sys
    with TemporaryDirectory() as tmp:
        for arm in ARMS:
            print(arm, verify(Path(tmp), Path(sys.argv[1]).resolve(strict=True), arm))
