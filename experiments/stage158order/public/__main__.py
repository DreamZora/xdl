"""Keep grouped and interleaved declarations on identical input and hardware checks."""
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


def fault(top, width, body):
    if top == "smooth":
        maximum = (1 << width) - 1
        return (body.replace("prior = prior)", "prior = d)"),
                (2, "weighted", 3 * maximum, 4 * maximum))
    return body.replace("pending ^ eligible", "pending | eligible"), ((1 << width) + 2, "blocked", 0, 1)


def replay(work, exe, request, mixed, rows, top, width, engine, baseline):
    cmd = [*sandbox(exe, work), "--session-v1"]
    read = request | dict(engine=engine)
    changed = read | dict(overlays={"/case/" + read["top"]: mixed})
    active = read if baseline else changed
    original = (work / read["top"]).read_text()
    broken, (i, signal, want, got) = fault(top, width, original if baseline else mixed)
    wrong = read | dict(overlays={"/case/" + read["top"]: broken})
    first, interleaved, hot, bad, recovered, undo = run(
        work, cmd, encode([read, changed, active, wrong, active, read]), 1)
    if baseline:
        error = interleaved["diagnostic"]
        require(not interleaved["ok"] and error["code"] == "E_SYNTAX", error)
        require(error["primary"]["line"] == (10 if top == "smooth" else 7), error)
        interleaved = first
    else:
        cold, = run(work, cmd, encode([changed]))
        require(cold["ok"] and cold["artifacts"] == interleaved["artifacts"], "cold edit")
    expected = trace(rows, "sim", engine)
    for reply in (first, interleaved, hot, recovered, undo):
        require(reply["ok"], reply.get("diagnostic"))
        compare(reply["trace"], expected)
    require(hot["plan_reused"] and not hot["rebuilt"], "wrong reuse")
    require(first["artifacts"] == undo["artifacts"] and
            hot["artifacts"] == interleaved["artifacts"] == recovered["artifacts"], "stale edit")
    diag = bad["diagnostic"]
    event = dict(index=i, kind="sample", phase="after", signal=signal, inputs=rows[i-1]["inputs"],
                 expected=want, actual=got)
    require(not bad["ok"] and diag["code"] == "E_MISMATCH" and diag["event"] == event, diag)
    compare(bad["trace"], expected[:i-1])
    return first["artifacts"], interleaved["artifacts"], event


def check(case, exe, jit, baseline, synth):
    top, width, inputs, outputs, rows = case
    filename = top + ".xdl"
    libs = ["weight.xdl"] if top == "smooth" else []
    request = dict(version=1, top=filename, libs=libs, emit=EMIT, sim="inputs.jsonl",
                   no_source_comments=True)
    texts = [(HERE / style / filename).read_text().replace("W: pos = 4", f"W: pos = {width}")
             for style in ("grouped", "mixed")]
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for lib in libs:
            (work / lib).write_bytes((HERE / lib).read_bytes())
        (work / filename).write_text(texts[0])
        (work / request["sim"]).write_text(encode(rows))
        args = work, exe, request, texts[1], rows, top, width
        checked = replay(*args, "interpreter", baseline)
        if jit:
            require(replay(*args, "orc", baseline) == checked, "ORC changed hardware or failure")
        grouped, mixed, event = checked
        report = dict(top=top, width=width, samples=len(rows), first=event)
        for style, source, artifacts in zip(["grouped", "mixed"], texts, (grouped, mixed), strict=True):
            if baseline and style == "mixed":
                break
            ir = artifacts["ir"]
            definitions = ir.get("definitions", {top: ir})
            paths = artifacts["netmap"]["paths"]
            registers = {path + "." + name: sig["width"]
                         for path, unit in paths.items() for name, sig in definitions[unit]["signals"].items()
                         if sig["role"] == "register"}
            want = {"smooth.acc": width + 2, "smooth.prior": width} if libs else {}
            require(registers == want and set(paths) == ({top, "smooth.taps"} if libs else {top}), paths)
            report["register_bits"] = sum(registers.values())
            if synth:
                (work / filename).write_text(source)
                cost, exports = hardware(work, exe, top, request, inputs, outputs, rows)
                require(all(artifacts[fmt].encode() == body for fmt, body in exports.items()),
                        "isolated and saved hardware differ")
                if style == "mixed":
                    require(cost == report["grouped"], cost)
                report[style] = cost
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--jit", action="store_true")
    parser.add_argument("--simulation-only", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    for case in cases():
        report = check(case, exe, args.jit, args.baseline, not args.simulation_only)
        print(json.dumps(report, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
