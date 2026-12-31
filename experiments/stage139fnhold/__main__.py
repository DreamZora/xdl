"""Replay the backup-reader migration and the paired mailbox edits."""
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.iteration.standalone import isolated_run
from experiments.stage5.runner import edit
from experiments.stage78lang import require
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, hardware, write_rows
from .oracle import FAULTS, mailbox, selector

HERE = Path(__file__).resolve().parent


def same(hot, cold):
    for key in ("ok", "diagnostic", "artifacts", "trace"):
        require(hot.get(key) == cold.get(key), (key, hot.get("diagnostic"), cold.get("diagnostic")))


def replay(work, exe, req, reply, case, state):
    top = Path(req["top"]).stem
    require(reply["ok"], reply.get("diagnostic"))
    require(reply["trace"] == expected(case[2]), top)
    result, _ = hardware(work, exe, top, req, *case)
    for fmt, cost in result["costs"].items():
        require(cost["flops"] == state, (fmt, top, cost))
    return result


def mismatch(reply, signal, want, got):
    diag = reply["diagnostic"]
    event = dict(index=2, phase="after", signal=signal, expected=want, actual=got)
    require(diag["code"] == "E_MISMATCH" and event.items() <= diag["event"].items(), diag)
    return event


def fault(name, text, reply):
    require(not reply["ok"], name)
    if name == "wrong_station":
        return mismatch(reply, "recorded", 9, 2)
    if name == "bias_hold":
        return mismatch(reply, "correction", 8, 0)
    diag = reply["diagnostic"]
    at = diag["primary"]
    token = text.splitlines()[at["line"]-1][at["column"]-1:at["end_column"]-1]
    require(at["file"] == "selector.xum" and diag["instance"] == "selector", diag)
    want = dict(same_width=("E_TYPE", "spare"), lost_sign=("E_TYPE", "spare_bias"),
                category=("E_CONSTRAINT", "T"))[name]
    require((diag["code"], token) == want and not reply.get("trace"), diag)
    result = dict(code=diag["code"], token=token, at=at)
    if name == "category":
        decl = diag["secondary"]
        constraint = text.splitlines()[decl["line"]-1][decl["column"]-1:decl["end_column"]-1]
        require(constraint == "word" and "Reading" in diag["message"], diag)
        result.update(constraint=constraint, declaration=decl)
    return result


def inspect(reply, width, flipped):
    signals = reply["artifacts"]["ir"]["signals"]
    for name in ("live", "spare", "saved", "recorded"):
        layout = signals[name]["layout"]
        shifts = {f["name"]: f["low"] for f in layout["fields"]}
        require(layout["name"] == "Reading" and
                shifts == (dict(station=0, fault=3) if flipped else dict(station=1, fault=0)), layout)
    for name in ("live_bias", "spare_bias", "bias", "correction"):
        require(signals[name]["type"] == f"sint[{width}]", signals[name])
    for name in ("tick", "age"):
        require(signals[name]["type"] == "uint[4]", signals[name])


def migrate(work, exe, arm):
    path = work / "selector.xum"
    text = (HERE / arm / path.name).read_text()
    path.write_text(text)
    req = dict(version=1, top=path.name, libs=[], emit=EMIT, sim="base.jsonl")
    base = selector()
    write_rows(work, base[2], req["sim"])
    faults = {name: edit(text, *pair) for name, pair in FAULTS.items()}
    if arm == "generic":
        faults["category"] = edit(text, "fn pick[T: type]", "fn pick[T: type(word)]")
    changes = dict(narrow=(1, False), wide=(65, False), flipped=(4, True))
    requests = [req, req]
    altered = {}
    for name, (width, flipped) in changes.items():
        source = (edit(text, "struct Reading { station: uint[3], fault: bit }",
                       "struct Reading { fault: bit, station: uint[3] }")
                  if flipped else edit(text, "pos = 4", f"pos = {width}"))
        altered[name] = source
        write_rows(work, selector(width, flipped)[2], f"{name}.jsonl")
    for name, source in {**altered, **faults}.items():
        rows = f"{name}.jsonl" if name in changes else req["sim"]
        requests.extend([dict(req, overlays={str(path): source}, sim=rows), req])
    first, repeat, *others = session(work, exe, requests)
    require(first["ok"] and not repeat["rebuilt"] and repeat["plan_reused"], first.get("diagnostic"))
    same(first, repeat)
    inspect(first, 4, False)
    # Isolate the actual Xumi invocation, including a type error and its recovery.
    run = isolated_run(work, exe)
    path.write_text(faults["same_width"])
    run(path.name, "--emit", "gates", error="E_TYPE")
    path.write_text(text)
    isolated = json.loads(run("--session-v1", data=(json.dumps(req) + "\n").encode()))
    same(isolated, first)
    rejected = {}
    variants = dict(base=replay(work, exe, req, first, base, 13))
    for name, request, hot, undo in zip([*changes, *faults], requests[2::2], others[::2],
                                        others[1::2], strict=True):
        cold, = session(work, exe, [request])
        same(hot, cold)
        same(undo, first)
        if name in faults:
            rejected[name] = fault(name, faults[name], hot)
            continue
        require(hot["ok"] and hot["rebuilt"] == ["selector"], hot.get("diagnostic"))
        width, flipped = changes[name]
        inspect(hot, width, flipped)
        path.write_text(altered[name])
        variants[name] = replay(work, exe, request, hot, selector(width, flipped), 9 + width)
        path.write_text(text)
    return dict(variants=variants, faults=rejected)


def edits(arm, source, answer):
    # A change to any declaration, call site or state update is out of scope.
    functions = re.compile(r"(    fn [^\n]+ \{\n).*?(    \}\n)", re.S)
    skeleton = lambda body: functions.sub(r"\1\2", body)
    expected_count = 2 if arm == "generic" else 5
    require(len(functions.findall(answer)) == expected_count and skeleton(source) == skeleton(answer), arm)
    added = removed = 0
    for op, i, j, k, m in SequenceMatcher(None, source.splitlines(), answer.splitlines()).get_opcodes():
        if op != "equal":
            added += m-k
            removed += j-i
    return dict(added=added, removed=removed)


def draft(work, exe, arm):
    start = HERE / "edit" / ("generic/mailbox.xum" if arm == "generic" else "mailbox.xum")
    folder = submitted(HERE / "answers") / arm
    elapsed = int((folder / "end").read_text()) - int((folder / "start").read_text())
    require(0 < elapsed <= 900_000_000_000, elapsed)
    source, answer = start.read_text(), (folder / "mailbox.xum").read_text()
    path = work / "mailbox.xum"
    path.write_text(source)
    req = dict(version=1, top=path.name, libs=[], emit=EMIT, sim="mailbox.jsonl")
    case = mailbox()
    write_rows(work, case[2], req["sim"])
    original, hot = session(work, exe, [req, dict(req, overlays={str(path): answer})])
    failure = mismatch(original, "head", 7, 24)
    path.write_text(answer)
    cold, = session(work, exe, [req])
    same(hot, cold)
    report = replay(work, exe, req, hot, case, 16)
    return dict(report, template_fault=failure, elapsed_ns=elapsed, changes=edits(arm, source, answer))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    result = {}
    for arm in ("original", "generic"):
        with TemporaryDirectory() as tmp:
            result[arm] = migrate(Path(tmp), exe, arm)
        with TemporaryDirectory() as tmp:
            result[arm]["mailbox"] = draft(Path(tmp), exe, arm)
    require(result["original"]["variants"] == result["generic"]["variants"], "migration cost")
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
