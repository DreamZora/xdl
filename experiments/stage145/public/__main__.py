"""Check numeric generics in a queue scheduler and an image residual pipeline."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang import require
from experiments.stage96.runner import EMIT
from experiments.stage107.__main__ import hardware
from experiments.stage141events.__main__ import sandbox
from experiments.stage141hold.__main__ import compare, encode, run, trace

from .oracle import cases, energy, reserve

HERE = Path(__file__).resolve().parent


def faults(top, source, width):
    if top == "energy":
        wrong = source.replace("pair, gain)", "pair, as_uint(gain))")
        swapped = source.replace("plus(errors[0], errors[2])", "plus(errors[0], errors[0])")
        return wrong, swapped, ("balance", 1 << (width - 1), 0)
    wrong = source.replace("needed, stride)", "needed, as_sint(stride))")
    swapped = source.replace("plus(payload, header)", "plus(payload, payload)")
    return wrong, swapped, ("granted", 0, 1)


def numeric_shapes(artifacts, top, width):
    if top == "energy":
        array, element, shape = "powers", 2 * width, "sint"
        reduced, total, product = "high_power", "pair", "adjusted"
    else:
        array, element, shape = "slots", width + 1, "uint"
        reduced, total, product = "available", "needed", "size"
    signals = artifacts["ir"]["signals"]
    layout = signals[array]["layout"]
    require(layout["shape"] == [3] and layout["element"] == f"{shape}[{element}]", layout)
    for pin, bits in [(reduced, element), (total, width + 1), (product, width + 4)]:
        require(signals[pin]["type"] == f"{shape}[{bits}]", signals[pin])


def session(work, cmd, req, source, width, rows, engine, variant):
    top = Path(req['top']).stem
    base = req | dict(engine=engine)
    wrong, swapped, first = faults(top, source, width)

    def replace(text):
        require(source != text, "fault was not injected")
        return base | dict(overlays={"/case/" + req["top"]: text})

    requests = [base, base, replace(wrong), base, replace(swapped), base]
    cold, hot, bad, undo, fault, repair = run(work, [*cmd, "--session-v1"], encode(requests), 1)
    want = trace(rows, "sim", engine)
    for item in (cold, hot, undo, repair):
        require(item["ok"], item.get("diagnostic"))
        compare(item["trace"], want)
        require(cold["artifacts"] == item["artifacts"], "stale hardware after repair")
    require(not cold["plan_reused"] and hot["plan_reused"] and not hot["rebuilt"], "wrong reuse")
    diag = bad["diagnostic"]
    require(not bad["ok"] and "artifacts" not in bad and diag["code"] == "E_TYPE", diag)
    at = diag['primary']
    line = wrong.splitlines()[at["line"] - 1]
    token = line[at['column']-1:at['end_column']-1]
    if variant == "generic":
        body = diag["secondary"]
        definition = wrong.splitlines()[body["line"] - 1]
        require(token == "product" and
                definition[body["column"]-1:body["end_column"]-1] == "mul", diag)
    else:
        require(token == ("as_uint" if top == "energy" else "as_sint"), diag)
    numeric_shapes(cold["artifacts"], top, width)
    fail = fault["diagnostic"]
    require(not fault["ok"] and fail["code"] == "E_MISMATCH", fail)
    compare(fault["trace"], want[:1])
    pin, expected, actual = first
    event = dict(index=2, kind="sample", phase="after", signal=pin, inputs=rows[1]['inputs'],
                 expected=expected, actual=actual)
    require(fail["event"] == event, fail)
    return cold["artifacts"], dict(wrong_sign=dict(line=at["line"], token=token), first=event)


def inference(work, cmd, req, source, rows, engine):
    # Invent a zero in the disabled branch: its arguments have no type.
    if req["top"] == "energy.xdl":
        call, enabled, typ = "plus(errors[0], errors[2])", "sample", "sint"
    else:
        call, enabled, typ = "plus(payload, header)", "issue", "uint"
    branch = f"{enabled} ? {call} : "
    untyped = source.replace(call, branch + "plus(0, 0)")
    typed = source.replace(call, branch + f"plus[T = {typ}[W]](0, 0)")
    key = "/case/" + req["top"]
    plan = req | dict(engine=engine)
    failed, first, hot, undo = run(work, [*cmd, "--session-v1"], encode(
        plan | dict(overlays={key: edited}) for edited in (untyped, typed, typed, source)), 1)
    diag = failed["diagnostic"]
    at = diag["primary"]
    line = untyped.splitlines()[at["line"] - 1]
    require(not failed["ok"] and "artifacts" not in failed and diag["code"] == "E_PARAM"
            and line[at["column"] - 1:].startswith("plus(0, 0)"), diag)
    require(hot["plan_reused"] and first["artifacts"] == hot["artifacts"], "explicit type reuse")
    for result in (first, hot, undo):
        require(result["ok"], result.get("diagnostic"))
        compare(result["trace"], trace(rows, "sim", engine))
    return dict(code=diag["code"], line=at["line"], explicit=typ)


def widen(work, cmd, req, source, rows, variant, engine):
    # With W=2 the operands are initially both three bits wide.
    top = Path(req["top"]).stem
    if top == "energy":
        wide = list(energy(2, factor=4))
        pin, kind, result, goal = "gain", "sint", "balance", 32
    else:
        wide = list(reserve(2, factor=4))
        pin, kind, result, goal = "stride", "uint", "transfer", 90
    require(wide[2]["expect"][result] == goal, wide[2])
    port = f"in {pin}: {kind}"
    edit = source.replace(port + "[3]", port + "[4]")
    # Widen the output and the register, leaving the function unchanged.
    for label in [f"out {result}", "reg weighted" if top == "energy" else "reg bytes"]:
        edit = edit.replace(f"{label}: {kind}[W + 4]", f"{label}: {kind}[W + 5]")
    before = f"b: {kind}[3]) -> {kind}[W + 4]"
    after = f"b: {kind}[4]) -> {kind}[W + 5]"
    repair = edit.replace(before, after)
    require(edit != source and (edit == repair) == (variant == "generic"), "incorrect edits")
    (work / "wide.jsonl").write_text(encode(wide))
    key = "/case/" + req["top"]
    base = req | dict(engine=engine)
    changed = base | dict(sim="wide.jsonl", overlays={key: repair})
    requests = [base, changed, changed, base]
    if edit != repair:
        requests.insert(1, changed | dict(overlays={key: edit}))
    replies = run(work, [*cmd, "--session-v1"], encode(requests), int(edit != repair))
    if edit != repair:
        error = replies.pop(1)
        require(not error["ok"] and error["diagnostic"]["code"] == "E_TYPE", error)
    first, updated, hot, undo = replies
    for item, vectors in ((first, rows), (updated, wide), (hot, wide), (undo, rows)):
        require(item["ok"], item.get("diagnostic"))
        compare(item["trace"], trace(vectors, "sim", engine))
    require(hot["plan_reused"] and updated["artifacts"] == hot["artifacts"]
            and not updated["plan_reused"] and first["artifacts"] == undo["artifacts"],
            "wrong invalidation")
    return dict(changed_pin=pin, width=4, third=goal, signature_edit=edit != repair)


def replay(exe, variant, case, jit, synth):
    top, width, inputs, outputs, rows = case
    filename = top + ".xdl"
    source = (HERE / variant / filename).read_text().replace("W: pos = 3", f"W: pos = {width}")
    req = dict(version=1, top=filename, libs=[], emit=EMIT, sim="sample.jsonl", no_source_comments=True)
    with TemporaryDirectory() as directory:
        work = Path(directory)
        (work / filename).write_text(source)
        (work / req["sim"]).write_text(encode(rows))
        cmd = sandbox(exe, work)
        artifacts, report = session(work, cmd, req, source, width, rows, "interpreter", variant)
        if jit:
            actual = session(work, cmd, req, source, width, rows, "orc", variant)
            require(actual == (artifacts, report), "engine-dependent artifacts or failure")
        if variant == "generic":
            report["ambiguous"] = inference(work, cmd, req, source, rows, "interpreter")
            if jit:
                require(report["ambiguous"] == inference(work, cmd, req, source, rows, "orc"),
                        "engine-dependent inference")
        if width == 2:
            report["widen"] = widen(work, cmd, req, source, rows, variant, "interpreter")
            if jit:
                require(report["widen"] == widen(work, cmd, req, source, rows, variant, "orc"),
                        "engine-dependent widening")
        if synth:
            result, files = hardware(work, exe, top, req, inputs, outputs, rows)
            require(all(content == artifacts[fmt].encode() for fmt, content in files.items()),
                    "CLI and isolated session differ")
            signals = artifacts["ir"]["signals"]
            declared = sum(s["width"] for s in signals.values() if s["role"] == "register")
            require(declared == sum(outputs.values()), signals)
            report["register_bits"] = declared
            report.update(result)
        return report


def switch(exe, engine):
    """Alternate signed and unsigned modules at the same unsaved source path."""
    with TemporaryDirectory() as directory:
        work = Path(directory)
        cmd = [*sandbox(exe, work), "--session-v1"]
        sources = {name: (HERE / "generic" / (name + ".xdl")).read_text()
                   for name in ("energy", "reserve")}
        (work / "active.xdl").write_text(sources["energy"])
        requests, wanted = [], []
        schedule = list(cases())
        for top, width, _, _, rows in schedule + schedule[:1]:
            filename = f"{top}{width}.jsonl"
            (work / filename).write_text(encode(rows))
            req = dict(version=1, top="active.xdl", emit=EMIT, engine=engine, sim=filename,
                       overlays={"/case/active.xdl": sources[top]}, params={"W": width})
            requests.extend([req, req])
            wanted.append(trace(rows, "sim", engine))

        replies = run(work, cmd, encode(requests))
        for req, expected, warm, repeat in zip(requests[::2], wanted, replies[::2],
                                               replies[1::2], strict=True):
            cold, = run(work, cmd, encode([req]))
            for result in (cold, warm, repeat):
                require(result["ok"], result.get("diagnostic"))
                compare(result["trace"], expected)
                require(result["artifacts"] == cold["artifacts"], "cross-project contamination")
            require(not cold["plan_reused"] and repeat["plan_reused"], "wrong project reuse")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--baseline", action="store_true", help="check the old explicit designs only")
    parser.add_argument("--jit", action="store_true", help="also run the ORC engine")
    parser.add_argument("--simulation-only", action="store_true", help="omit external synthesis and HDL replay")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if not args.baseline:
        switch(compiler, "interpreter")
        if args.jit:
            switch(compiler, "orc")
    for case in cases():
        top, width, *_ = case
        pair = dict(top=top, width=width)
        for name in (("explicit",) if args.baseline else ("explicit", "generic")):
            pair[name] = replay(compiler, name, case, args.jit, not args.simulation_only)
        if not args.baseline:
            require(pair["explicit"]["first"] == pair["generic"]["first"], "first mismatch shifted")
            if not args.simulation_only:
                require(pair["explicit"]["costs"] == pair["generic"]["costs"], pair)
        print(json.dumps(pair, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
