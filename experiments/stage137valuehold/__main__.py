"""Replay retained inputs and paired edits against a standalone native binary."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.iteration.standalone import isolated_run
from experiments.stage5.runner import edit
from experiments.stage78lang.replay import require
from experiments.stage96.runner import EMIT, equal
from experiments.stage107.__main__ import expected, hardware, write_rows

from .oracle import FAULTS, badges, cues, routes

HERE = Path(__file__).resolve().parent
LAYOUT = {
    "routes": ("incoming", "Route", "saved", "Pair"),
    "cues": ("cue", "Cue", "saved", "Bank"),
    "badge": ("incoming", "Badge", "slot", "Badge"),
}
PINS = {
    "badge": (dict(clk=1, rst=1, cancel=1, lock=1, claim=1, word_in=5),
              dict(active=1, tier=2, late=1, raw=5)),
    "routes": (dict(clk=1, rst=1, pause=1, clear=1, drop=1, load=1, idx=1, raw=6),
               dict(a=2, b=2, a_neg=1, b_neg=1, a_seen=1, b_seen=1, words=12)),
    "cues": (dict(clk=1, rst=1, erase=1, freeze=1, left=1, right=1, word_in=7),
             dict(enabled=1, length=3, loud=1, backup=7)),
}


def diagnostic(reply):
    require(not reply["ok"], "expected a real failure")
    error = reply["diagnostic"]
    out = dict(code=error["code"], line=error["primary"]["line"],
               column=error["primary"]["column"])
    if out["code"] == "E_MISMATCH":
        event = error["event"]
        out.update((k, event[k]) for k in ("phase", "signal", "index", "expected", "actual"))
    return out


def session(run, ops, status=0):
    data = "".join(json.dumps(op) + "\n" for op in ops)
    replies = list(map(json.loads, run("--session-v1", data=data.encode(), status=status).splitlines()))
    equal(len(replies), len(ops), "missing session reply")
    return replies


def replay(exe, case, rows, *, faults=None, mismatch=None):
    with TemporaryDirectory() as directory:
        work = Path(directory)
        src = case.read_text()
        tmp = work / case.name
        tmp.write_text(src)
        write_rows(work, rows, "inputs.jsonl")
        req = dict(version=1, top=tmp.name, libs=[], emit=EMIT, sim="inputs.jsonl")
        run = isolated_run(work, exe)
        if mismatch is not None:
            first = diagnostic(session(run, [req], status=1)[0])
            equal((first["index"], first["signal"], first["expected"], first["actual"]),
                  mismatch, "starting design")
            return first
        cold, hot = session(run, [req, req])
        require(not hot["rebuilt"] and hot["plan_reused"], "unchanged design was not reused")
        trace = expected(rows)
        for reply in (cold, hot):
            require(reply["ok"], reply.get("diagnostic"))
            require(reply["trace"] == trace, "wrong native trace")
            require(reply["artifacts"] == cold["artifacts"], "stale artifacts")
        ir = cold["artifacts"]["ir"]
        signals = ir["signals"]
        decoded, item, register, state = LAYOUT[case.stem]
        equal(signals[decoded]["layout"]["name"], item, decoded)
        equal(signals[register]["layout"]["name"], state, register)
        equal(signals[register]["reset_value"], 0, register)
        equal([k for k, v in signals.items() if v["role"] == "register"], [register], case)
        errors = {}
        for key, (before, after, code) in (faults or {}).items():
            bad = dict(req, overlays={"/project/" + case.name: edit(src, before, after)})
            fail, = session(run, [bad], status=1)
            initial, changed, fixed = session(run, [req, bad, req], status=1)
            equal(changed["diagnostic"], fail["diagnostic"], key)
            for reply in (initial, fixed):
                require(reply["ok"] and reply["trace"] == trace
                        and reply["artifacts"] == cold["artifacts"], f"{key} recovery")
            diag = diagnostic(fail)
            equal(diag["code"], code, key)
            if code != "E_MISMATCH":
                # Both decoders are legal. A Copy first conflicts with a Route
                # when the two values meet in the next line's mux.
                token = "drop ? Route.zero" if key == "nominal" else before
                equal(diag["line"], src[:src.index(token)].count("\n") + 1, key)
            else:
                equal(diag["phase"], "after", key)
            errors[key] = diag
        report, _ = hardware(work, exe, case.stem, req, *PINS[case.stem], rows)
        report.update(faults=errors, nodes=len(ir["nodes"]))
        return report


def compare(exe):
    route_rows = list(routes())
    smoke = list(map(json.loads, (HERE / "routes.jsonl").read_text().splitlines()))
    equal(smoke, route_rows[:9], "manual replay")
    faults = dict(FAULTS, order=("Route { seen:bit, gate:uint[2]",
                                "Route { gate:uint[2], seen:bit", "E_MISMATCH"))
    pair = {
        "plain": replay(exe, HERE / "plain/routes.xum", route_rows),
        "whole": replay(exe, HERE / "whole/routes.xum", route_rows, faults=faults),
    }
    return dict(routes=pair,
                cues=paired(exe, HERE / "edit/cues.xum", list(cues()), (4, "enabled", 0, 1)),
                badge=paired(exe, HERE / "badge/badge.xum", list(badges()), (9, "active", 1, 0)))


def paired(exe, source, rows, mismatch):
    edits = {"starting_mismatch": replay(exe, source, rows, mismatch=mismatch)}
    start = source.read_text()
    _, item, _, state = LAYOUT[source.stem]
    for name in ("explicit", "whole"):
        path = submitted(HERE / "answers") / name / source.name
        text = path.read_text()
        equal(text.split("reg ")[0], start.split("reg ")[0], "changed interface")
        equal(text[text.index("drive "):], start[start.index("drive "):], "changed output")
        if name == "whole":
            require(f"unpack({item},word_in)" in text.replace(" ", ""), name)
            equal(text.count(f"{state}.zero"), 2, "initial and runtime zero")
        else:
            require("unpack(" not in text and ".zero" not in text, name)
        edits[name] = replay(exe, path, rows)
    return edits


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = compare(args.compiler.resolve(strict=True))
    if args.verify:
        equal(result, json.loads((HERE / "results.json").read_text()), "replay")
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
