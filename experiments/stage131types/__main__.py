"""Compare each scalar at the caller's pins, in isolation and in synthesized hardware."""

import argparse
from itertools import chain, product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage78lang.replay import require
from experiments.stage96.runner import EMIT
from experiments.stage107.__main__ import expected, hardware, write_rows

HERE = Path(__file__).parent


def tilt(width):
    sign = 1 << (width - 1)
    axis = word = 0

    def read():
        return dict(axis=axis, reading=word, negative=int(word >= sign),
                    level=int(word == 0 and axis % 2 == 1))

    reset = dict(rst=1, update=1, source_id=5, angle=sign)
    yield dict(inputs=reset, expect=read())
    values = range(sign * 2) if width <= 5 else [0, 1, sign - 1, sign, sign + 1, sign * 2 - 1]
    for source, angle in product(range(8), values):
        before = read()
        axis, word = source, angle
        yield dict(inputs=dict(rst=0, update=1, source_id=source, angle=angle),
                   before=before, expect=read())
        yield dict(inputs=dict(rst=0, update=0, source_id=7 - source, angle=sign * 2 - 1 - angle),
                   before=read(), expect=read())
    before = read()
    axis = word = 0
    yield dict(inputs=reset, before=before, expect=read())


def route(width):
    grant_class = count = mark_class = halt = 0

    def read():
        can_send = count > 0 and grant_class != 3
        if halt and grant_class == mark_class:
            can_send = False
        return dict(grant_class=grant_class, remaining=count,
                    mark_class=mark_class, stopped=halt, allowed=int(can_send))

    reset = dict(rst=1, grant=1, mark=1, flow=2, credits=1, paused=1)
    yield dict(inputs=reset, expect=read())
    cases = product(range(4), range(1 << width), range(2), range(2), range(2))
    for flow, credits, paused, grant, mark in chain([(1, 1, 0, 1, 0)], cases):
        before = read()
        if grant:
            grant_class, count = flow, credits
        if mark:
            mark_class, halt = flow, paused
        yield dict(inputs=dict(rst=0, grant=grant, mark=mark, flow=flow,
                               credits=credits, paused=paused),
                   before=before, expect=read())
    before = read()
    grant_class = count = mark_class = halt = 0
    yield dict(inputs=reset, before=before, expect=read())


def cases():
    for w in (1, 5, 65):
        yield ("tilt", w, dict(clk=1, rst=1, update=1, source_id=3, angle=w),
               dict(axis=3, reading=w, negative=1, level=1), list(tilt(w)))
    for w in (1, 4):
        yield ("route", w, dict(clk=1, rst=1, grant=1, mark=1, flow=2, credits=w, paused=1),
               dict(grant_class=2, remaining=w, mark_class=2, stopped=1, allowed=1), list(route(w)))


def checked_fault(top, width, typed, source):
    if top == "tilt":
        if typed:
            return source.replace("Value = sint[W]", "Value = uint[W]"), "E_TYPE"
        return source.replace("signed_angle <", "sample.saved <"), "E_MISMATCH"
    if width == 1:
        if typed:
            return source.replace("data = credits", "data = paused"), "E_TYPE"
        return source.replace("data = credits", "data = slice(paused, 0, 0)"), "E_MISMATCH"
    return source.replace("enable = grant", "enable = mark"), "E_MISMATCH"


def replay(work, compiler, top, width, inputs, outputs, rows, typed):
    source = top + ".xum"
    folder = HERE if typed else HERE / "width"
    default = 5 if top == "tilt" else 1
    text = (folder / source).read_text().replace(f"W: pos = {default}]", f"W: pos = {width}]")
    (work / source).write_text(text)
    (work / "tagged_word.xum").write_text((folder / "tagged_word.xum").read_text())
    write_rows(work, rows, "samples.jsonl")

    req = dict(version=1, top=source, libs=["tagged_word.xum"], emit=EMIT, sim="samples.jsonl")
    wrong, code = checked_fault(top, width, typed, text)
    edit = dict(req, overlays={"/project/" + source: wrong})
    commands = "".join(json.dumps(r) + "\n" for r in (req, req, edit, req))
    run = isolated_run(work, compiler)
    replies = run("--session-v1", data=commands.encode(), status=1)
    cold, hot, failed, fixed = map(json.loads, replies.splitlines())
    for reply in (cold, hot, fixed):
        require(reply["ok"], reply.get("diagnostic"))
        require(reply["trace"] == expected(rows), (top, width, "trace"))
        require(reply["artifacts"] == cold["artifacts"], (top, width, "stale export"))
    require(not hot["rebuilt"] and hot["plan_reused"], "missing reuse")
    diag = failed["diagnostic"]
    require(not failed["ok"] and diag["code"] == code, diag)
    fault = dict(code=code)
    if code == "E_MISMATCH":
        event = diag["event"]
        if top == "route":
            first = 2
            signal = "remaining" if width == 1 else "grant_class"
        else:
            first = next(i for i, row in enumerate(rows, 1) if row["expect"]["negative"])
            signal = "negative"
        require((event["phase"], event["index"], event["signal"]) == ("after", first, signal), event)
        fault.update(first=event["index"], signal=event["signal"])
    else:
        line = diag["primary"]["line"]
        require("data = " in wrong.splitlines()[line - 1], diag)
        fault.update(line=line)
    artifacts = cold["artifacts"]
    defs = artifacts["ir"]["definitions"]
    if typed:
        instances = {"sample": f"sint[{width}]"} if top == "tilt" else {
            "grant_slot": f"uint[{width}]", "pause_slot": "bit"}
        for name, value_type in instances.items():
            symbol = artifacts["netmap"]["paths"][top + "." + name]
            leaf = defs[symbol]
            require(leaf["type_parameters"]["Value"]["type"] == value_type, leaf["type_parameters"])
            require(leaf["signals"]["data_q"]["type"] == value_type, leaf["signals"]["data_q"])
            tag_pin = "source_id" if top == "tilt" else "flow"
            tag = artifacts["signature"]["inputs"][tag_pin]["layout"]
            require(leaf["type_parameters"]["Tag"] == tag == leaf["signals"]["label_q"]["layout"], name)
    report, _ = hardware(work, compiler, top, req, inputs, outputs, rows)
    report.update(fault=fault, definitions=len(defs))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    result = {}
    for top, width, *pins in cases():
        pair = {}
        for variant in ("width", "typed"):
            with TemporaryDirectory() as directory:
                pair[variant] = replay(Path(directory), exe, top, width, *pins, variant == "typed")
        require(pair["width"]["costs"] == pair["typed"]["costs"], (top, width, pair))
        result[f"{top}_{width}"] = pair
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
