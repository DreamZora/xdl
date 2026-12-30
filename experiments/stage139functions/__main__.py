"""Exercise whole-value selection and equality in two independent state machines."""
import argparse
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage78lang.replay import require
from experiments.stage96.runner import EMIT
from experiments.stage107.__main__ import expected, hardware, write_rows

HERE = Path(__file__).resolve().parent


def words(width):
    sign = 1 << (width - 1)
    if width <= 5:
        return range(1 << width)
    return [0, 1, sign - 1, sign, sign + 1, 2 * sign - 1]


def motion(width):
    """Keep a destination tuple and a signed integer, not two hardware muxes."""
    modulus = 1 << width
    target = (0, 0)
    velocity = 0

    def read():
        rail, dock = target
        return dict(position=rail * 2 + dock, speed=velocity % modulus, reverse=int(velocity < 0))

    reset = dict(rst=1, stop=0, load=1, request=5, rate=1)
    yield dict(inputs=reset, expect=read())
    for request, rate in product(range(7, -1, -1), words(width)):
        for stop, load in [(0, 1), (0, 0), (1, 1), (0, 1), (1, 0)]:
            before = read()
            offered = request if load else 7 - request
            raw = rate if load else modulus - 1 - rate
            if stop:
                target, velocity = (0, 0), 0
            elif load:
                target = divmod(offered, 2)
                velocity = raw if raw < modulus // 2 else raw - modulus
            pins = dict(rst=0, stop=stop, load=load, request=offered, rate=raw)
            yield dict(inputs=pins, before=before, expect=read())
    before = read()
    target, velocity = (3, 1), -1
    yield dict(inputs=dict(rst=0, stop=0, load=1, request=7, rate=modulus - 1),
               before=before, expect=read())
    before = read()
    target, velocity = (0, 0), 0
    yield dict(inputs=reset, before=before, expect=read())


def journal(width):
    """Flush invalidates history but, unlike reset, leaves the displayed pair intact."""
    last = (0, 0)
    valid = False
    reset = dict(rst=1, flush=0, offer=1, origin=7, message=1)
    seen = dict(recorded=0, duplicate=0, last_key=0, last_code=0)
    yield dict(inputs=reset, expect=seen)
    for k, x in product(range(8), words(width)):
        for flush, offer, origin, message in [
            (0, 1, k, x), (0, 1, k, x), (0, 1, k, x ^ 1), (0, 1, k ^ 1, x ^ 1),
            (0, 0, k, x), (0, 1, k ^ 1, x ^ 1), (1, 1, k, x), (0, 1, k ^ 1, x ^ 1),
        ]:
            pins = dict(rst=0, flush=flush, offer=offer, origin=origin, message=message)
            recorded = duplicate = 0
            if flush:
                valid = False
            elif offer:
                if valid and (origin, message) == last:
                    duplicate = 1
                else:
                    last = origin, message
                    valid = True
                    recorded = 1
            current = dict(recorded=recorded, duplicate=duplicate, last_key=last[0], last_code=last[1])
            yield dict(inputs=pins, before=seen, expect=current)
            seen = current
    yield dict(inputs=reset, before=seen, expect=dict(recorded=0, duplicate=0, last_key=0, last_code=0))


def cases():
    for w in (1, 3, 5, 65):
        yield ("motion", w, dict(clk=1, rst=1, stop=1, load=1, request=3, rate=w),
               dict(position=3, speed=w, reverse=1), list(motion(w)))
    for w in (1, 3, 65):
        yield ("journal", w, dict(clk=1, rst=1, flush=1, offer=1, origin=3, message=w),
               dict(recorded=1, duplicate=1, last_key=3, last_code=w), list(journal(w)))


def faults(top, text):
    if top == "motion":
        wrong = text.replace("velocity, rate)", "velocity, target)")
        swapped = text.replace("(stop, load, target", "(load, stop, target")
        return wrong, "target", swapped, (2, "position", 7, 0)
    wrong = text.replace("message, code_q)", "message, key_q)")
    swapped = text.replace(" & same", " | same")
    return wrong, "key_q", swapped, (4, "recorded", 1, 0)


def replay(work, exe, variant, top, width, inputs, outputs, rows):
    filename = top + ".xdl"
    default = 5 if top == "motion" else 3
    source = (HERE / variant / filename).read_text()
    source = source.replace(f"W: pos = {default}]", f"W: pos = {width}]")
    (work / filename).write_text(source)
    write_rows(work, rows, "sim.jsonl")

    req = dict(version=1, top=filename, libs=[], emit=EMIT, sim="sim.jsonl", no_source_comments=True)
    wrong, token, swapped, first = faults(top, source)
    edit_type = dict(req, overlays={"/project/" + filename: wrong})
    edit_logic = dict(req, overlays={"/project/" + filename: swapped})
    requests = (req, req, edit_type, req, edit_logic, req)
    commands = "".join(json.dumps(r) + "\n" for r in requests)
    run = isolated_run(work, exe)
    output = run("--session-v1", data=commands.encode(), status=1)
    cold, hot, rejected, undo_type, mismatch, undo_logic = map(json.loads, output.splitlines())
    want = expected(rows)
    for reply in (cold, hot, undo_type, undo_logic):
        require(reply["ok"], reply.get("diagnostic"))
        require(reply["trace"] == want, (top, width, variant, "trace"))
        require(reply["artifacts"] == cold["artifacts"], (top, width, variant, "stale export"))
    require(not hot["rebuilt"] and hot["plan_reused"], "missing reuse")
    error = rejected["diagnostic"]
    require(not rejected["ok"] and error["code"] == "E_TYPE", error)
    at = error["primary"]
    line = wrong.splitlines()[at["line"] - 1]
    require(line[at["column"] - 1:at["end_column"] - 1] == token, error)
    diag = mismatch["diagnostic"]
    require(not mismatch["ok"] and diag["code"] == "E_MISMATCH", diag)
    event = diag["event"]
    require(event["phase"] == "after" and
            tuple(event[k] for k in ("index", "signal", "expected", "actual")) == first, event)

    signals = cold["artifacts"]["ir"]["signals"]
    if top == "motion":
        record, word, expected_type, state_bits = "target", "velocity", f"sint[{width}]", width + 3
    else:
        record, word, expected_type, state_bits = "key_q", "code_q", f"uint[{width}]", width + 6
    require(signals[word]["type"] == expected_type, signals[word])
    require(signals[record]["layout"] == cold["artifacts"]["signature"]["inputs"][
        "request" if top == "motion" else "origin"]["layout"], signals[record])
    report, files = hardware(work, exe, top, req, inputs, outputs, rows)
    require(all(c["flops"] == state_bits for c in report["costs"].values()), report)
    for fmt, data in files.items():
        require(data == cold["artifacts"][fmt].encode(), (top, width, fmt, "CLI vs isolated session"))
    report["type_error"] = dict(code=error["code"], line=at["line"], token=token)
    report["logic_error"] = event
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    result = {}
    for case in cases():
        top, width, *_ = case
        pair = {}
        for variant in ("explicit", "generic"):
            with TemporaryDirectory() as directory:
                pair[variant] = replay(Path(directory), exe, variant, *case)
        require(pair["explicit"]["costs"] == pair["generic"]["costs"], (top, width, pair))
        result[f"{top}_{width}"] = pair
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
