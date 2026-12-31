"""Apply the independent 8b RAM and N3 Quant expectations to three source spellings."""
from hashlib import sha256
import json

from ...syntax.check import packed
from ...syntax.check_ram import select_mode
from ...syntax.verify_rtl import run
from ...stage8b.storage.rtl import bench, bits

from ...conv.quant import __main__ as quant
from ...stage5.runner import edit
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest
from ...stage8b.hardware.runner import replay, synthesize
from ...stage8b.simulation import trace
from ...stage8b.storage.oracle import Case, ram
from ..banks import RAM
from .front import rejection

VARIANTS = ("current", "local", "literal")


def checksum(text):
    return sha256(text.encode()).hexdigest()


def ram_source(case, variant, high=128):
    source = select_mode(RAM.read_text(), case.mode)
    expr = f"re ? {high} : 127"
    if variant == "current":
        return edit(source, "waddr, wdata,", f"waddr, {expr},")
    if variant == "local":
        local = "let chosen: uint[W] = " + expr
    elif variant == "literal":
        local = f"let chosen = re ? {high}u{case.width} : 127"
    else:
        raise ValueError(variant)
    return edit(source, "write cells(waddr, wdata,",
                local + "\n        write cells(waddr, chosen,")


def ram_vectors(case, high=128, primed=False):
    pins = [r["inputs"] for r in case.rows()]
    if primed:
        # Full writes through the real interface. These occur after reset,
        # with synchronous read disabled, before the first request.
        pins[1:1] = [pins[0] | dict(rst=0, re=0, waddr=i) for i in range(case.depth)]
    effective = (p | dict(wdata=high if p["re"] else 127) for p in pins)
    # Retain the stimulus on the unused input. Only the independent model
    # sees replacement data, computed before the reference applies the mask.
    return [r | dict(inputs=p) for r, p in zip(
        ram(case.width, case.depth, case.mode, effective), pins, strict=True)]


def unaffected(work, original, candidate, cmd):
    artifacts = {}
    for target in ("ir", *quant.TARGETS):
        data = success(invoke(work, [original, *cmd], "--emit", target))
        if success(invoke(work, [candidate, *cmd], "--emit", target)) != data:
            raise ValueError(f"unchanged source changed its {target} output")
        artifacts[target] = checksum(data)
    return artifacts

def inspect_unwritten(work, case, rows, original):
    """Require the exact optimization counterexample, including every later bit."""
    inputs, _ = case.ports
    (work / "inputs.bin").write_text("".join(packed(inputs, r["inputs"]) + "\n" for r in rows))
    (work / "tb.sv").write_text(bench(case, len(rows)))
    changes = []
    for artifact in (original, "mapped.v"):
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", artifact, "tb.sv")
        words = run(work, "vvp", "sim").splitlines()
        if len(words) != 2 * len(rows):
            raise ValueError("short RAM trace")
        for i, actual in enumerate(words[1:], 1):
            phase = ("before", "after")[i % 2]
            expected = bits(rows[i//2][phase]["q"], case.width)
            if actual != expected:
                changes.append((artifact, i//2 + 1, phase, expected, actual))
    if changes != [("mapped.v", n, phase, "xxxxxxxxx", "0xxxxxxxx")
                   for n, phase in ((2, "after"), (3, "before"), (3, "after"), (4, "before"))]:
        raise ValueError(f"unexpected unknown-bit differences {changes[:6]}")
    return changes


def memories(work, original, binary, orc, quick):
    results = {}
    for width, high, primed in ((8, 128, False), (9, 128, False), (9, 128, True), (9, 384, False)):
        case = Case("read_old", width, 3)
        rows = ram_vectors(case, high, primed)
        cmd = ["input.xdl", "-P", f"W={width}", "-P", "D=3"]
        (work / "events.jsonl").write_text(trace.stimuli(rows))
        for variant in VARIANTS:
            source = ram_source(case, variant, high)
            (work / "input.xdl").write_text(source)
            item = dict(samples=len(rows), source=checksum(source), vectors=digest(work/"events.jsonl"))
            if variant == "current":
                item["identical"] = unaffected(work, original, binary, cmd)
            prog = original if variant == "current" else binary
            raw = success(invoke(work, [prog, *cmd], "--events", "events.jsonl", "--known-bits"))
            failure = trace.compare(rows, case.ports[1], raw)
            if failure:
                raise ValueError(f"RAM {width} {variant}: {failure}")
            item["trace"] = checksum(raw)
            if orc:
                (work / "samples.jsonl").write_text(trace.samples(rows))
                fail = invoke(work, [orc, *cmd], "--sim", "samples.jsonl", "--engine", "orc")
                if (fail.returncode != 1 or fail.stdout or
                        "E_TARGET: LLVM ORC does not support memory cells" not in fail.stderr):
                    raise ValueError(fail.stderr[:200])
                item["orc"] = "E_TARGET"
            if not quick:
                item["hardware"] = {}
                for target in quant.TARGETS:
                    text = success(invoke(work, [prog, *cmd], "--emit", target))
                    artifact, cost = synthesize(work, case, target, text)
                    if width == 9 and high == 128 and not primed:
                        cost["unwritten_differences"] = inspect_unwritten(work, case, rows, artifact)
                    else:
                        replay(work, case, rows, artifact, None)
                    item["hardware"][target] = dict(sha256=checksum(text), **cost)
            results[f"{width}/{high}/{int(primed)}/{variant}"] = item
    # Keep W=8 sources fixed. An operand suffix is not a parameter reference.
    fixed = ram_source(Case("read_old", 8, 3), "literal")
    (work / "input.xdl").write_text(fixed)
    error = rejection(invoke(work, [binary, "input.xdl", "-P", "W=9"], "--emit", "ir"), fixed)
    if error["code"] != "E_TYPE" or "Uint(9)" not in error["message"]:
        raise ValueError(error)
    return dict(cases=results, frozen_suffix=error)


def quantizers(work, original, binary, orc, quick):
    results = {}
    rows = list(quant.inputs()) if not quick else [(v, 4) for v in (-129, -128, 0, 10879, 10880)]
    (work / quant.SPEC.name).write_bytes(quant.SPEC.read_bytes())
    quant.prepare(work, rows)
    for variant, zero in zip(VARIANTS, ("let zero = wide & 0", "let zero: uint[34] = 0",
                                        "let zero = 0u34"), strict=True):
        source = quant.SOURCE.read_text().replace("let zero = wide & 0", zero)
        (work / quant.SOURCE.name).write_text(source)
        item = dict(samples=len(rows), source=checksum(source), vectors=digest(work/"vectors.jsonl"))
        if variant == "current":
            item["identical"] = unaffected(work, original, binary, [quant.SOURCE.name])
        prog = original if variant == "current" else binary
        ir = json.loads(success(invoke(work, [prog, quant.SOURCE.name], "--emit", "ir")))
        item["nodes"] = len(ir["nodes"])
        item["spec"] = digest(work / quant.SPEC.name)
        quant.simulate(work, prog, "interpreter", rows, None)
        if orc:
            quant.simulate(work, orc, "orc", rows, None)
        if not quick:
            item["hardware"] = {t: quant.hardware(work, prog, t, rows, None) for t in quant.TARGETS}
        results[variant] = item
    return results
