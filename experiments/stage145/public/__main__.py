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

from .oracle import cases

HERE = Path(__file__).resolve().parent


def faults(top, source, width):
    if top == "energy":
        wrong = source.replace("pair, gain)", "pair, as_uint(gain))")
        swapped = source.replace("plus(errors[0], errors[2])", "plus(errors[0], errors[0])")
        return wrong, swapped, ("balance", 1 << (width - 1), 0)
    wrong = source.replace("needed, stride)", "needed, as_sint(stride))")
    swapped = source.replace("plus(payload, header)", "plus(payload, payload)")
    return wrong, swapped, ("granted", 0, 1)


def session(work, cmd, req, source, width, rows, engine):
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
    require(token in line and token, diag)
    fail = fault["diagnostic"]
    require(not fault["ok"] and fail["code"] == "E_MISMATCH", fail)
    compare(fault["trace"], want[:1])
    pin, expected, actual = first
    event = dict(index=2, kind="sample", phase="after", signal=pin, inputs=rows[1]['inputs'],
                 expected=expected, actual=actual)
    require(fail["event"] == event, fail)
    return cold["artifacts"], dict(wrong_sign=dict(line=at["line"], token=token), first=event)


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
        artifacts, report = session(work, cmd, req, source, width, rows, "interpreter")
        if jit:
            actual = session(work, cmd, req, source, width, rows, "orc")
            require(actual == (artifacts, report), "engine-dependent artifacts or failure")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--baseline", action="store_true", help="check the old explicit designs only")
    parser.add_argument("--jit", action="store_true", help="also run the ORC engine")
    parser.add_argument("--simulation-only", action="store_true", help="omit external synthesis and HDL replay")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    for case in cases():
        top, width, *_ = case
        pair = dict(top=top, width=width)
        for name in (("explicit",) if args.baseline else ("explicit", "generic")):
            pair[name] = replay(compiler, name, case, args.jit, not args.simulation_only)
        print(json.dumps(pair, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
