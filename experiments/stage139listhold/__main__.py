"""Check a sealed wiring order and the paired display edits, including first drafts."""
import argparse
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.iteration.standalone import isolated_run
from experiments.stage78lang import require
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, hardware, write_rows
from experiments.stage131hold.__main__ import replace, same
from .oracle import display, loom

HERE = Path(__file__).resolve().parent


def reject(reply, text, code, token):
    diag = reply["diagnostic"]
    at = diag["primary"]
    actual = text.splitlines()[at["line"] - 1][at["column"] - 1:at["end_column"] - 1]
    require(not reply["ok"] and not reply.get("trace")
            and diag["code"] == code and token == actual, diag)
    return dict(code=code, token=token, at=at)


def check_hardware(work, exe, top, req, reply, case, bits):
    require(reply["ok"] and reply["trace"] == expected(case[2]), reply.get("diagnostic"))
    result, _ = hardware(work, exe, top, req, *case)
    costs = result.pop("costs")
    for fmt, cost in costs.items():
        require(cost["flops"] == bits and cost == costs["sv"], (fmt, cost))
    return dict(result, cost_each=costs["sv"])


def acquisition(work, exe, arm, width):
    # Only the parameter default changes, so the session and all four exports
    # consume exactly the same source without separate overrides.
    path = work / "loom.xum"
    text = replace((HERE / arm / path.name).read_text(), "pos=3", f"pos={width}")
    path.write_text(text)
    (work / "slot.xum").write_bytes((HERE / "slot.xum").read_bytes())
    case = loom(width)
    write_rows(work, case[2], "loom.jsonl")
    req = dict(version=1, top=path.name, libs=["slot.xum"], emit=EMIT, sim="loom.jsonl")

    # Exchange equal-width physical inputs before slicing; enables and destinations stay put.
    swap = replace(text, "const SIZES", "const SRC = [5, 4, 0, 2]\n    const SIZES")
    swap = swap.replace("$at(ACTIVE, i)*(W+3)", "$at(SRC, i)*(W+3)")
    edits = {"swap": swap}
    if arm == "migrated":
        edits.update(bounds=replace(text, "(4, 6)", "(4, 2)"),
                     shape=replace(text, "$range(0, 4)", "[{pin=1}]"),
                     mask=replace(text, "1, 0, 1, 0", "1, 0, 2, 0"))
    faults = [dict(req, overlays={str(path): source}) for source in edits.values()]
    first, hot, *events = session(work, exe, [req, req, *(q for bad in faults for q in (bad, req))])
    same(first, hot)
    require(hot["plan_reused"] and not hot["rebuilt"], arm)
    paths = {"loom": "loom"}
    for number, offset in [(4, 3), (5, 1), (0, 0), (2, 2)]:
        paths[f"loom.lane$gen${number}"] = f"slot$W${width+offset}"
    require(first["artifacts"]["netmap"]["paths"] == paths, paths)
    failures = {}
    for (name, source), fault, bad, undo in zip(
            edits.items(), faults, events[::2], events[1::2], strict=True):
        same(first, undo)
        same(bad, session(work, exe, [fault])[0])
        if name == "swap":
            event = dict(index=2, phase="after", signal="frame", expected=1, actual=1 << (width+3))
            diag = bad["diagnostic"]
            require(diag["code"] == "E_MISMATCH" and event.items() <= diag["event"].items(), diag)
            failures[name] = event
        else:
            expected_error = dict(bounds=("E_RANGE", "2"), shape=("E_CONST", "LOW"),
                                  mask=("E_RANGE", "2"))
            failures[name] = reject(bad, source, *expected_error[name])
    if arm == "migrated":
        run = isolated_run(work, exe)
        path.write_text(edits["mask"])
        run(path.name, "--lib", "slot.xum", "--emit", "ir", error="E_RANGE")
        path.write_text(text)
        clean = run("--session-v1", data=(json.dumps(req) + "\n").encode())
        same(first, json.loads(clean))
    return dict(paths=paths, failures=failures,
                replay=check_hardware(work, exe, "loom", req, first, case, 4*width+6))


def panel_variants(arm, text):
    yield "answer", text
    if arm == "old":
        # Manual follow-up edits, not additional blind answers.
        for mode, pins in [("moved", "7, 9, 10, 1, 2, 5"), ("mask", "9, 10, 11, 3, 4, 6")]:
            yield mode, replace(text, "8, 10, 11, 2, 3, 6", pins)
    else:
        yield "moved", replace(replace(text, "(8, 12)", "(7, 11)"), "(2, 7)", "(1, 6)")
        yield "mask", replace(text, "1, 0, 1, 1, 1, 1, 0, 0, 1", "0, 1, 1, 1, 0, 1, 1, 0, 1")


def panel(work, exe, arm):
    folder = submitted(HERE / "answers") / arm
    start, end = json.loads((folder.parent / "times.json").read_text())[arm]
    seconds = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    require(0 < seconds <= 900, arm)
    path = work / "panel.xum"
    template = (HERE / "edit" / path.name).read_text()
    path.write_text(template)
    req = dict(version=1, top=path.name, libs=[], emit=EMIT, sim="start.jsonl")
    for mode in ("start", "answer", "moved", "mask"):
        write_rows(work, display(mode)[2], mode + ".jsonl")
    first, negative = session(work, exe, [req, dict(req, sim="answer.jsonl")])
    require(first["ok"] and first["trace"] == expected(display("start")[2]), arm)
    diag = negative["diagnostic"]
    event = dict(index=3, phase="after", signal="lamps", expected=0, actual=1)
    require(diag["code"] == "E_MISMATCH" and event.items() <= diag["event"].items(), diag)
    names = ["first"] if arm == "old" else ["first", "fix1", "fix2"]
    attempts = [(folder / (name + ".xum")).read_text() for name in names]
    base = template.splitlines()
    for answer in attempts:
        lines = answer.splitlines()
        require(lines[0] == base[0] and lines[(2 if arm == "old" else 6):] == base[2:], arm)
    public = session(work, exe, [dict(version=1, top=path.name, emit=["ir"],
                                     overlays={str(path): answer}) for answer in attempts])
    failed = []
    if arm == "new":
        failed.append(reject(public[0], attempts[0], "E_NAME", "true"))
        failed.append(reject(public[1], attempts[1], "E_CONST", "=="))
    require(public[-1]["ok"], arm)
    versions = list(panel_variants(arm, attempts[-1]))
    requests = [dict(req, sim=mode + ".jsonl", overlays={str(path): source})
                for mode, source in versions]
    replies = session(work, exe, [*requests, requests[0]])
    same(replies[0], replies[-1])
    results = {}
    for (mode, source), reply in zip(versions, replies[:-1], strict=True):
        path.write_text(source)
        cold = dict(req, sim=mode + ".jsonl")
        same(reply, session(work, exe, [cold])[0])
        results[mode] = check_hardware(work, exe, "panel", cold, reply, display(mode), 0)
    return dict(seconds=seconds, failures=failed, stale_template=event, replay=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    captures = {}
    for width in (1, 3, 9):
        pair = {}
        for arm in ("original", "migrated"):
            with TemporaryDirectory() as tmp:
                pair[arm] = acquisition(Path(tmp), exe, arm, width)
        for key in ("paths", "replay"):
            require(pair["original"][key] == pair["migrated"][key], (width, key))
        require(pair["original"]["failures"]["swap"] == pair["migrated"]["failures"]["swap"],
                "swapped wires")
        captures[width] = pair["migrated"]
    drafts = {}
    for arm in ("old", "new"):
        with TemporaryDirectory() as tmp:
            drafts[arm] = panel(Path(tmp), exe, arm)
    require(drafts["old"]["replay"] == drafts["new"]["replay"], "hardware or coverage differs")
    panels = drafts["new"].pop("replay")
    drafts["old"].pop("replay")
    print(json.dumps(dict(acquisition=captures, edits=drafts, panels=panels), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
