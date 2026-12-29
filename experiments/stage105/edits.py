"""Compare each edited V1 response with a fresh compiler and then undo it."""

from ..stage6a.oracle import vectors_text
from ..stage78lang.replay import require
from ..stage96.runner import session


def mutations():
    yield ("transpose", "missing_column", "lane[r][c],", "lane[r][C],", "E_NAME")
    yield ("transpose", "dynamic_coordinate", "lane[r][c],", "lane[r][words],", "E_CONST")
    yield ("transpose", "duplicate_column", "lane[r][c],", "lane[r][0],", "E_MISMATCH")
    yield ("pick_2d", "invalid_column", "stripe.valid & lane.valid", "stripe.valid", "E_MISMATCH")
    yield ("profiles", "repeat_head", "(c + 1)*R*W - 1, c*R*W", "R*W - 1, 0", "E_MISMATCH")
    leaf = "let node[N + i] = cat(zeros, slice(words, W * (i + 1) - 1, W * i))"
    yield ("profiles", "drop_tail", leaf,
           "if i == N - 1 { let node[N + i]: uint[W + bits(N - 1)] = 0 } else {" + leaf + "}",
           "E_MISMATCH")
    yield ("interrupts", "no_transpose", "grouped.columns", "requests", "E_MISMATCH")


def verify(work, compiler, case, request):
    stim = work / "stim.jsonl"
    stim.write_text(vectors_text(case))
    req = dict(request, sim=stim.name)
    results = {}
    for top, label, old, new, code in mutations():
        if case.name != top:
            continue
        path = work / req["top"]
        if label == "drop_tail":
            path = work / "sum_tree.xdl"
        body = path.read_text()
        require(body.count(old) == 1, (path.name, label))
        changed = dict(req, overlays={str(path): body.replace(old, new)})
        clean, = session(work, compiler, [changed])
        initial, hot, restored = session(work, compiler, [req, changed, req])
        require(initial["ok"] and restored["ok"] and not hot["ok"] and not clean["ok"], label)
        require(all(initial[k] == restored[k] for k in ("trace", "artifacts")), label)
        diag = hot["diagnostic"]
        require(diag == clean["diagnostic"] and diag["code"] == code, diag)
        loc = diag["primary"]
        require(loc and loc["column"] < loc["end_column"], loc)
        if code == "E_MISMATCH":
            event = diag["event"]
            require(initial["trace"][:event["index"]-1] == hot["trace"] == clean["trace"], event)
        results[label] = diag
    return results
