"""Two-state replay, deliberate faults, and expansion limits."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage6a.oracle import _check, vectors_text
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..stage22.hardware import FORMATS, replay
from ..stage22.project import refusal
from ..stage46d.runner import LIB, MATH, simulate
from ..syntax.verify_rtl import ROOT
from . import cases, paired

HERE = Path("experiments/stage48hw")
FAULTS = {
    "mask": ("Distance_W17_K65", "shl(data_in, amount)", "shl(data_in, slice(amount, 4, 0))",
             (14, "after", "left", 0, 1)),
    "sign": ("Distance_W3_K2", "sar(data_in, amount)", "shr(data_in, amount)",
             (18, "after", "signed_right", 6, 2)),
    "source": ("Fixed_W3", "repeat(data_in, 2)", "repeat(data_in ^ 1, 2)",
               (1, "after", "doubled", 0, 9)),
}


def jobs():
    for case in cases():
        yield case, "candidate"
        if paired(case):
            yield case, "library"
        for name, (key, *_) in FAULTS.items():
            if key == case.key:
                yield case, name


def prepare(work, case, variant, exe):
    reference = variant == "library"
    top = (HERE/"library" if reference else HERE)/(case.name + ".xum")
    cmd, files, graph = [exe, str(top)], [top], {case.name: {}}
    params = dict(case.params)
    if reference:
        w = params["W"]
        require(paired(case), "unmatched reference")
        params.pop("K")
        files += [LIB/(name + ".xum") for name in ("math", *MATH)]
        cmd += ["--library", f"std.math={LIB}/math.xum"]
        child = "std$math$$XShift$W$" + str(w)
        graph = {"Distance": dict(clear=child, extend=child), child: {}}
    for name in files:
        (work/name).parent.mkdir(parents=True, exist_ok=True)
        (work/name).write_bytes((ROOT/name).read_bytes())
    for name, value in params.items():
        cmd += ["-P", f"{name}={value}"]
    (work/"pins.jsonl").write_text(vectors_text(case))
    if variant in FAULTS:
        _, old, new, _ = FAULTS[variant]
        (work/top).write_text(edit((work/top).read_text(), old, new))
    return cmd, graph, {str(path): digest(work/path) for path in files}


def run_case(case, variant, compiler, orc, baseline, quick):
    with TemporaryDirectory(prefix="xumi-word-") as tmp:
        work = Path(tmp)
        cmd, graph, files = prepare(work, case, variant, compiler)
        fault = FAULTS[variant][-1] if variant in FAULTS else None
        engines = dict(interpreter=simulate(work, cmd, case, "interpreter", fault))
        width = next((w for w in (*case.inputs.values(), *case.outputs.values()) if w > 128), None)
        if width is not None:
            engines["orc"] = refusal(work, [orc, *cmd[1:], "--engine", "orc", "--sim", "pins.jsonl"],
                                     "E_TARGET", f"up to 128 bits, got {width} bits")
        else:
            engines["orc"] = simulate(work, [orc, *cmd[1:]], case, "orc", fault)
        meta = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
        require(meta["sources"] == files, "missing source or stale digest")
        children = {name: {k: v["definition"] for k, v in node["instances"].items()}
                    for name, node in meta["definitions"].items()}
        require(children == graph, "unexpected specialization")
        hashes = {key: value["sha256"] for key, value in meta["outputs"].items()}
        if variant == "library":
            old = [baseline, *cmd[1:]]
            engines["baseline"] = simulate(work, old, case, "interpreter")
            prior = json.loads(success(invoke(work, old, "--emit", "netmap")))
            require(prior == meta, "library output changed when feature enabled")
        ir = json.loads(success(invoke(work, cmd, "--emit", "ir")))
        definitions = ir.get("definitions", {case.name: ir})
        nodes = sum(len(module["nodes"]) for module in definitions.values())
        cost = {}
        if not quick:
            for target in FORMATS:
                text = success(invoke(work, cmd, "--emit", target))
                require(sha256(text.encode()).hexdigest() == hashes[target], "stale output")
                cost[target] = replay(work, case, graph, target, text, fault, 0)
                if case.name in ("Fixed", "Copies") and not fault:
                    require(cost[target]["combinational"] == 0, "static wiring added cells")
        return dict(samples=len(case.vectors), vectors=digest(work/"pins.jsonl"), nodes=nodes,
                    outputs=hashes, engines=engines, cost=cost, first=list(fault) if fault else None)


def limits(compiler, orc, baseline):
    with TemporaryDirectory(prefix="xumi-range-") as tmp:
        work = Path(tmp)
        ref = next(c for c in cases() if paired(c))
        cmd, _, _ = prepare(work, ref, "library", compiler)
        errors = {"library": refusal(work, [*cmd[:-1], "W=65"], "E_CONSTRAINT", "W <= 64 failed")}
        cmd, _, _ = prepare(work, ref, "candidate", compiler)
        errors["disabled"] = refusal(work, [baseline, cmd[1]], "E_CALL", "shl/2")
        errors["zero"] = refusal(work, [*cmd[:-1], "K=0"], "E_PARAM", "positive K")
        for expr, code, detail in (
            ("repeat(x,0)", "E_RANGE", "positive count"),
            ("repeat(x,x)", "E_CONST", "got signal x"),
            ("repeat(x,9223372036854775808)", "E_RANGE", "representable result width"),
            (f"repeat(x,{2 ** 128 + 1})", "E_RANGE", "representable result width"),
            ("repeat(b,1)", "E_TYPE", "expected Uint(2), got Uint(1)"),
            ("shr(b,x)", "E_TYPE", "shift data must be uint"),
            ("shl(x,b)", "E_TYPE", "shift distance must be a natural or uint"),
            ("sar(x,0-1)", "E_CONST", "negative elaboration value"),
        ):
            (work/"Neg.xum").write_text(
                "module Neg(in x:uint[2], in b:bit, out y:uint[2]) {\n    drive y = " + expr + "\n}\n")
            errors[expr] = refusal(work, [compiler, "Neg.xum", "--emit", "ir"], code, detail)
            require(errors[expr].startswith("Neg.xum:2:"), "diagnostic lost expression location")
        # A narrow output cannot hide an oversized intermediate.
        (work/"Wide.xum").write_text(
            "module Wide[N:pos = 1048577](in b:bit, out y:bit) { drive y = bit_at(repeat(b,N), N-1) }\n")
        (work/"one.jsonl").write_text('{"inputs":{"b":1},"expect":{"y":1}}\n')
        cmd = [compiler, "Wide.xum"]
        jit = [orc, "Wide.xum", "--engine", "orc", "--sim", "one.jsonl", "-P"]
        for engine, test in (("interpreter", [*cmd, "-P", "N=1048576", "--sim", "one.jsonl"]),
                             ("orc", [*jit, "N=128"])):
            row, end = success(invoke(work, test)).splitlines()
            _check(row, dict(after=dict(y=1), before=None, sample=1), "maximum value width")
            _check(end, dict(checked=1, engine=engine, samples=1, status="ok"), "engine at maximum")
        errors["jit"] = refusal(work, [*jit, "N=129"], "E_TARGET", "up to 128 bits, got 129 bits")
        errors["sim"] = refusal(work, [*cmd, "--sim", "one.jsonl"], "E_TARGET", "limited to 1048576")
        errors["gates"] = refusal(work, [*cmd, "--emit", "gates"], "E_TARGET", "exceeds 1048576")
        return errors
