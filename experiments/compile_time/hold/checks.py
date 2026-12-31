"""Check one independent migration, its faults and two isolated pulse edits."""

from dataclasses import replace
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.checks import (
    check_structure, command, invoke, rejection, session, simulate, successful,
)
from experiments.constant_math.hold.fixtures import clock
from experiments.constant_math.hold.hardware import FORMATS, hardware
from experiments.stage39c import require
from .fixtures import PLOT, PULSE

HERE = Path(__file__).resolve().parent


def reject_override(work, compiler, file, overrides):
    errors = {}
    for key, value in overrides.items():
        args = command(compiler, file, {key: value})
        out = invoke(work, [*args, "--emit", "ir"])
        error = out.stderr.strip()
        require(out.returncode == 1 and not out.stdout and "E_PARAM:" in error
                and key in error and "(end column " in error, (args, error))
        errors[key] = error
    return errors


def evaluate(compiler, path, cases):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        name = path.name
        (work/name).write_bytes(path.read_bytes())
        if cases[0].top == "plot":
            illegal = dict(MODE=3)
            hidden = dict(X_LAST=5, Y_LAST=5, XW=3, YW=3)
        else:
            illegal = dict(ON_MS=11)
            hidden = dict(ACTIVE=4, TOTAL=12, W=4)
        constraint = rejection(work, command(compiler, name, illegal))
        overrides = reject_override(work, compiler, name, hidden)
        session(work, compiler, name, [case.params for case in cases], cases)
        stats, generated = [], []
        for index, case in enumerate(cases):
            args = command(compiler, name, case.params if index else {})
            graph = json.loads(successful(work, [*args, "--emit", "ir"]))
            nodes = check_structure(case, graph, case.params)
            simulate(work, args, case)
            formats = {}
            for fmt in FORMATS:
                text, formats[fmt] = hardware(work, args, case, fmt)
                generated.append(text)
            stats.append(dict(params=case.params, samples=len(case.rows), nodes=nodes,
                              state=sum(case.registers.values()), formats=formats))
        return dict(constraint=constraint, overrides=overrides, results=stats), generated


def mismatch(work, args, case, where):
    vectors = "".join(json.dumps(row)+"\n" for row in case.rows)
    result = invoke(work, [*args, "--sim", "-"], vectors)
    error = result.stderr.strip()
    require(result.returncode == 1 and "E_MISMATCH:" in error and where in error, error)
    return error


def template(compiler):
    work = HERE/"edit"
    simulate(work, [compiler, "pulse.xum"], PULSE[0])
    args = command(compiler, "pulse.xum", PULSE[1].params)
    return mismatch(work, args, PULSE[1], "sample 8 phase=after signal=stamp expected=3 actual=35")


def faulty_rows(kind):
    # The sealed defaults have three bits per coordinate. Operate on the
    # expected *wire* value, independently of how Xumi computes the flags.
    rows = []
    for vector in PLOT[0].rows:
        pins = vector["inputs"]
        word = vector["expect"]["stamp"]
        if kind == "fields":
            word = (word & 192) | ((word & 7) << 3) | ((word >> 3) & 7)
        elif kind == "endpoint" and pins["col"] == 5:
            word &= 63
        elif kind == "direction" and word & 128:
            word ^= 64
        clock(rows, pins, dict(stamp=word))
    return rows


def faults(compiler, work):
    original = (HERE/"plot"/"new.xum").read_text()
    mutations = {
        "fields": ("y: uint[YW], x: uint[XW]", "x: uint[XW], y: uint[YW]"),
        "endpoint": ("$ceil_div(", "$floor_div("),
        "direction": ("ok & bit_at(row, 0)", "ok & !bit_at(row, 0)"),
    }
    first = {}
    for kind, (old, new) in mutations.items():
        require(original.count(old) == 1, old)
        (work/"fault.xum").write_text(original.replace(old, new))
        faulty = replace(PLOT[0], rows=faulty_rows(kind))
        index, want, got = next(
            (i, a["expect"]["stamp"], b["expect"]["stamp"])
            for i, (a, b) in enumerate(zip(PLOT[0].rows, faulty.rows, strict=True), 1)
            if a["expect"] != b["expect"]
        )
        args = [compiler, "fault.xum"]
        mark = f"sample {index} phase=after signal=stamp expected={want} actual={got}"
        first[kind] = mismatch(work, args, PLOT[0], mark)
        for fmt in FORMATS:
            hardware(work, args, faulty, fmt)
    return first


def draft_info(arm, folder):
    initial = (HERE/"edit"/"pulse.xum").read_text()
    text = (folder/"pulse.xum").read_text()
    suffix = initial[initial.index("    struct Status"):]
    header = re.sub(r"//[^\n]*", "", text.split("    struct Status")[0])
    edits = SequenceMatcher(None, initial.splitlines(), text.splitlines()).get_opcodes()
    elapsed = int((folder/"end").read_text()) - int((folder/"start").read_text())
    symbols = ("const fn", "$uint_bits", "$packed_width")
    if arm == "new":
        method = all(token in header for token in symbols)
    else:
        method = "$bits" in header and all(token not in header for token in symbols)
    return dict(unchanged=text.endswith(suffix), method=method, elapsed_ns=elapsed,
                added=sum(d-c for tag, _, _, c, d in edits if tag != "equal"),
                removed=sum(b-a for tag, a, b, _, _ in edits if tag != "equal"))


def score(compiler, arm):
    drafts = sorted(p for p in (HERE/"answers"/arm).iterdir() if p.is_dir())
    require(0 < len(drafts) <= 3, drafts)
    history = []
    elapsed = 0
    for n, folder in enumerate(drafts, 1):
        require(folder.name == str(n), folder)
        draft = draft_info(arm, folder)
        history.append(draft)
        elapsed += draft["elapsed_ns"]
        public = invoke(folder, [compiler, "pulse.xum", "--emit", "ir"])
        draft.update(public=public.returncode, diagnostic=public.stderr.strip(), passed=False)
        if public.returncode != 0:
            continue
        require(n == len(drafts), "repair after public success")
        try:
            stats, outputs = evaluate(compiler, folder/"pulse.xum", PULSE)
        except ValueError as error:
            draft.update(failure=str(error))
            break
        draft.update(stats)
        draft["passed"] = (draft["method"] and draft["unchanged"] and 0 <= elapsed <= 480*10**9)
        return history, outputs
    return history, None
