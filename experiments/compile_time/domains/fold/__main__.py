"""Replay BlockFold signature, layout and channel-tag contracts on both compilers."""

from argparse import ArgumentParser
import json
from pathlib import Path
from subprocess import PIPE, Popen
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage92.sharing.__main__ import cold, hot

from .check import FILE, FORMATS, OLD, QUERY, cases, compile_case, extract
from .oracle import HERE, ORIGINAL, encode

TYPED = (HERE / "typed" / FILE).read_text()
LAYOUT = OLD.replace("uint[W + 1]", f"uint[{QUERY}]")
SWAPPED = LAYOUT.replace("fault: bit, value: uint[W]", "value: uint[W], fault: bit")


def widen(source):
    return source.replace("fault: bit", "fault: uint[2]").replace("fault = !ok", "fault = cat(!ok, !ok)")


def erroneous_edits():
    yield "tag_override", TYPED, dict(TAG=2), "E_PARAM"
    yield "slot_override", TYPED, dict(SLOT=4), "E_PARAM"
    yield "empty", TYPED, dict(N=0), "E_PARAM"
    yield "too_many", TYPED, dict(N=17), "E_CONSTRAINT"
    yield "bad_layout", TYPED, dict(LAYOUT=3), "E_CONSTRAINT"
    yield "dynamic_layout", TYPED.replace("if tagged(LAYOUT)", "if tagged(mode)"), {}, "E_CONST"
    yield "stale_width", widen(OLD), {}, "E_TYPE"
    yield "reordered_record", SWAPPED, {}, "E_MISMATCH"
    yield "skip_channel_check", TYPED.replace("if tagged(LAYOUT)", "if tagged(1)"), dict(LAYOUT=2), "E_MISMATCH"


def edits(work, exe):
    """Use the same file spelling and session; prove exact recovery after each fault."""
    file = work / FILE
    file.write_text(TYPED)
    (work / "short.jsonl").write_bytes((ORIGINAL / "short.jsonl").read_bytes())
    # Moving both tags with their values leaves the minimum unchanged. Only
    # checking channel numbers against slot positions exposes this swap.
    broken = encode([2, 7, 12], 4, 0, 1, 1, True, padding=1)
    first, second, third = broken["inputs"]["src_data"].to_bytes(3, "little")
    broken["inputs"]["src_data"] = int.from_bytes([second, first, third], "little")
    broken["expect"]["dst_data"] = 16
    (work / "broken.jsonl").write_text(json.dumps(broken) + "\n")
    req = dict(version=1, top=FILE, sim="short.jsonl", emit=["signature", "ir", "netmap", *FORMATS])
    cold(exe, work, dict(req, params=dict(LAYOUT=2), sim="broken.jsonl"))
    initial = cold(exe, work, req)
    report = {}
    with Popen([exe, "--session-v1"], cwd=work, stdin=PIPE, stdout=PIPE, text=True) as live:
        require(hot(live, req) == initial, "initial mismatch")
        for name, source, params, error in erroneous_edits():
            file.write_text(source)
            stimulus = "broken.jsonl" if name == "skip_channel_check" else "short.jsonl"
            query = dict(req, params=params, sim=stimulus)
            answer = hot(live, query)
            diag = answer["diagnostic"]
            require(diag == cold(exe, work, query, ok=False)["diagnostic"], name)
            require(diag["code"] == error, (name, diag))
            at = diag["primary"]
            require(at["file"] == FILE and extract(source, at), (name, at))
            if error in ("E_PARAM", "E_CONST", "E_CONSTRAINT"):
                if error == "E_PARAM":
                    token, = params
                else:
                    token = "mode" if error == "E_CONST" else "where"
                require(extract(source, at) == token, (name, at))
            if error == "E_MISMATCH":
                event = diag["event"]
                require((event["signal"], event["index"], event["phase"]) == ("dst_data", 1, "after"), event)
                expected = (2, 4) if name == "reordered_record" else (16, 2)
                require((event["expected"], event["actual"]) == expected, event)
            file.write_text(TYPED)
            recovered = hot(live, req)
            for field in ("artifacts", "trace"):
                require(recovered[field] == initial[field], (name, field))
            require(recovered["plan_reused"] == (error != "E_MISMATCH"), name)
            report[name] = dict(code=error, at=at, token=extract(source, at), event=diag["event"],
                                plan_reused=recovered["plan_reused"])
        live.stdin.close()
        require(live.wait(timeout=10) == 1, "faulty session must exit 1")
    return report


def run(work, old, new):
    results = {}
    for key, source, params in cases():
        original, expected = compile_case(work, old, source, params)
        replacement = TYPED if "LAYOUT" in params else LAYOUT
        migrated, actual = compile_case(work, new, replacement, params)
        require(original == migrated and expected == actual, (key, expected, actual))
        results[key] = expected
    params = dict(N=3, W=4)
    _, swapped = compile_case(work, new, SWAPPED, params, swapped=True)
    manual = widen(OLD).replace("uint[W + 1]", "uint[W + 2]")
    previous = compile_case(work, old, manual, params, wide=True)
    auto = compile_case(work, new, widen(LAYOUT), params, wide=True)
    require(previous == auto, "different widening with packed_width")
    return dict(cases=results, widened=auto[1], reordered=swapped, edits=edits(work, new))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("compiler", type=Path)
    options = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = run(Path(tmp), options.baseline.resolve(strict=True), options.compiler.resolve(strict=True))
        print(json.dumps(result, indent=2, sort_keys=True))
