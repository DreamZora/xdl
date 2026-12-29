"""Replay F66, signature constants, early calls and packed status side by side."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.constant_math.domains.__main__ import evaluate, expected
from experiments.constant_math.hold.checks import (
    FORMATS, check_structure, command, invoke, session, successful,
)
from experiments.stage39c import require
from experiments.stage5.runner import edit
from . import CASES, HERE, SOURCE
from .original import baseline

ENTRY = "fragment.xdl"
CONTROL = {"named": "inline", "derived": "inline", "policy": "manual", "packed": "record"}


def sources():
    old = SOURCE.read_text()
    derived, policy, record = ((HERE / kind / ENTRY).read_text()
                               for kind in ("derived", "policy", "record"))
    named = edit(old, "$bits(", "$uint_bits(")
    # Keep exactly the same generated bindings as policy, but use only F66 arithmetic.
    manual = edit(old, "    sync rising", "    const LAST = TOTAL - 1\n    sync rising")
    manual = edit(manual, "        next complete_q = take ? (beat < WHOLE) : complete_q",
                  """        if WHOLE == TOTAL {
            let full = beat < TOTAL
        } else {
            let full = beat < LAST
        }
        next complete_q = take ? full : complete_q""")
    manual = edit(manual, "beat == TOTAL - 1", "beat == LAST")
    packed = edit(record, "marks_q: uint[2]", "marks_q: uint[$packed_width(Marks)]")
    return dict(inline=old, named=named, derived=derived, manual=manual, policy=policy,
                record=record, packed=packed)


def replay(work, exe, source, scenarios):
    (work / ENTRY).write_text(source)
    session(work, exe, ENTRY, [case.params for case in scenarios], scenarios)
    for case in scenarios:
        args = command(exe, ENTRY, {} if case.params == CASES[0].params else case.params)
        graph = json.loads(successful(work, [*args, "--emit", "ir"]))
        nodes = check_structure(case, graph, case.params)
        spec = dict(name=case.params, top=case.top, inputs=dict(clk=1, **case.inputs),
                    outputs=case.outputs, rows=case.rows)
        hardware, cost, _ = evaluate(work, spec, args, expected(work, spec))
        yield hardware, dict(nodes=nodes, costs=cost)


def reject(work, exe, text, params, code, token):
    (work / ENTRY).write_text(text)
    req = dict(version=1, top=ENTRY, params=params, emit=["ir"])
    result = invoke(work, [exe, "--session-v1"], json.dumps(req)+"\n")
    require(result.returncode == 1 and not result.stderr, result)
    reply = json.loads(result.stdout)
    require(not reply["ok"] and "artifacts" not in reply, reply)
    diag = reply["diagnostic"]
    at = diag["primary"]
    line = text.splitlines()[at["line"] - 1]
    require(at["file"] == ENTRY and diag["code"] == code and
            line[at["column"]-1:at["end_column"]-1] == token, diag)
    return dict(code=code, primary=at, message=diag["message"])


def errors(work, exe, files):
    header = files["derived"]
    policy = files["policy"]
    packed = files["packed"]
    # Reaching the exact division in the wrong branch must not silently truncate.
    reversed_guard = edit(policy, "aligned(n, size) ?", "!aligned(n, size) ?")
    bad = dict(
        stale=reject(work, exe, header, {"TOTAL": 9, "BYTES": 32}, "E_PARAM", "TOTAL"),
        private=reject(work, exe, header, {"WORD_BYTES": 4}, "E_PARAM", "WORD_BYTES"),
        bad_bus=reject(work, exe, header, {"WORD_BITS": 31}, "E_DIV", "/"),
        wrong_arm=reject(work, exe, reversed_guard, {}, "E_DIV", "/"),
    )
    nested = bad["wrong_arm"]["message"]
    require("last_index(n=23, size=4)" in nested and "3:30" in nested, nested)
    # Both edits compile and retain the same public pin widths.
    witnesses = {}
    case = CASES[0]
    for key, source, pin, sample, want, got in [
        ("order", edit(packed, "complete: bit, tail: bit", "tail: bit, complete: bit"),
         "complete", 2, 1, 0),
        ("partial", edit(policy, "let full = beat < LAST", "let full = beat < TOTAL"),
         "complete", 22, 0, 1),
    ]:
        (work / ENTRY).write_text(source)
        witness = dict(signal=pin, sample=sample, phase="after", expected=want, actual=got)
        spec = dict(name=key, top=case.top, inputs=dict(clk=1, **case.inputs),
                    outputs=case.outputs, rows=case.rows, witness=witness)
        _, _, witnesses[key] = evaluate(work, spec, [exe, ENTRY], expected(work, spec), fault=True)
    return dict(diagnostics=bad, mismatches=witnesses)


def compare(work, old, exe):
    require(baseline(work, old) == json.loads((HERE / "baseline.json").read_text()), "baseline")
    files = sources()
    report = errors(work, exe, files)
    report["cases"] = cases = [
        dict(params=c.params, cycles=len(c.rows), width=c.inputs["beat"], variants={})
        for c in CASES
    ]
    controls = {}
    for kind, text in files.items():
        # Only the record transition changes named registers and output slicing.
        records = kind in ("record", "packed")
        scenarios = ([replace(c, registers={"marks_q": 2}) for c in CASES] if records else CASES)
        key = CONTROL.get(kind, kind)
        compiler = old if kind == key else exe
        generated = []
        for row, (outputs, metrics) in zip(cases, replay(work, compiler, text, scenarios), strict=True):
            row["variants"][kind] = metrics
            generated.append(outputs)
        if kind == key:
            controls[key] = generated
            # Retain unmodified F66 behavior on the new compiler as well.
            for case, outputs in zip(scenarios, generated, strict=True):
                args = command(exe, ENTRY, case.params)
                for fmt in FORMATS:
                    fresh = successful(work, [*args, "--emit", fmt, "--no-source-comments"])
                    require(outputs[fmt] == fresh, (kind, case.params, fmt))
        else:
            for row, ref, current in zip(cases, controls[key], generated, strict=True):
                require(ref == current and row["variants"][key] == row["variants"][kind],
                        (kind, key, row["params"]))
                # Link to measured values only after checking the emitted text and cost.
                row["variants"][kind] = dict(same_as=key)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        print(json.dumps(compare(Path(tmp), args.baseline.resolve(strict=True),
                                 args.compiler.resolve(strict=True)), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
