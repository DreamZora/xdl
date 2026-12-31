"""Audit mapped sources and replay the same oracle on all emitted formats."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.legacy_release import source as v1_source
from ..baselines.runner import check_fault
from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage6a.oracle import _check, _samples, vectors_text
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..stage22.hardware import FORMATS, replay
from ..stage22.project import refusal
from ..syntax.verify_rtl import ROOT
from . import arithmetic_case


HERE = Path("experiments/stage46d")
LIB = Path("stdlib/std")
MATH = ("XAddCarry", "XSubBorrow", "XMagnitude", "XSignedOrder", "XShiftBy", "XShift")
FFT = Path("examples/fft")
# Each change is made in an isolated source tree. The pin values are unsigned encodings.
FAULTS = {
    "wrap": ("Arithmetic_W8", LIB/"XAddCarry.xum", "over ? (sign ? low_limit : high_limit) : wrapped",
             "wrapped", (1, "after", "sum_s", 127, 254)),
    "borrow": ("Arithmetic_W1", LIB/"XSubBorrow.xum", "drive borrow_out = !", "drive borrow_out = ",
               (1, "after", "borrow", 0, 1)),
    "order": ("Arithmetic_W3", LIB/"XSignedOrder.xum", "drive less = lt", "drive less = a < b",
              (9, "after", "less", 0, 1)),
    "magnitude": ("Arithmetic_W4", LIB/"XMagnitude.xum", "drive magnitude = sign ?", "drive magnitude = !sign ?",
                  (33, "after", "magnitude", 1, 15)),
    "fill": ("Shifts_W3_N3", LIB/"XShiftBy.xum", "arithmetic & bit_at", "!arithmetic & bit_at",
             (33, "after", "fixed_right", 0, 7)),
    "mask": ("Shifts_W64_N64", LIB/"XShift.xum", "drive left = bit_at(sel, 6)", "drive left = 0",
             (385, "after", "left", 0, 1)),
    "logical": ("Alu32", HERE/"Alu32.xum", "arithmetic = arith", "arithmetic = 0",
                (350, "after", "y", 4294967295, 2147483647)),
    "fft": ("Fft4", HERE/"Butterfly8.xum", "add_lane.signed_sat", "add_lane.sum",
            (6, "after", "spectrum", 0x7F7F, 0xFCFC)),
    "no_round": ("Fft4", HERE/"wide/Narrow8.xum", "half ? rounded.rounded : value", "value",
                 (3, "after", "spectrum", 0x0002000200020002, 0x0003000300030003)),
}


def prepare(work, exe, case, variant):
    explicit = variant == "explicit"
    folder = HERE
    if case.name == "Fft4":
        folder = FFT
    elif explicit:
        folder = HERE/"ref" if case.name == "Saturate" else Path("examples/rv32")
    top = folder/(case.name+".xum")
    cmd = [exe, str(top)]
    paths = [top]
    if case.name == "Fft4":
        directory = FFT if explicit else HERE/"wide" if variant in ("wide", "no_round") else HERE
        members = ["Butterfly8.xum"] if directory == HERE else ["Butterfly8.xum", "Narrow8.xum"]
        for child in (directory/name for name in members):
            paths.append(child)
            cmd += ["--lib", str(child)]
    if (case.name == "Fft4" and not explicit) or (case.name == "Saturate" and explicit):
        cmd += ["--library", f"std.numeric={LIB}/numeric.xum"]
        paths += [LIB/"numeric.xum", LIB/"XRoundEven.xum",
                  LIB.parent/"trial/XNarrow.xum", LIB.parent/"trial/XExtend.xum"]
    if not explicit:
        cmd += ["--library", f"std.math={LIB}/math.xum"]
        paths += [LIB/(name+".xum") for name in ("math", *MATH)]
    for path in paths:
        (work/path).parent.mkdir(parents=True, exist_ok=True)
        (work/path).write_bytes(v1_source(path).read_bytes())
    for key, value in case.params.items():
        cmd += ["-P", f"{key}={value}"]
    (work/"pins.jsonl").write_text(vectors_text(case))
    if variant in FAULTS:
        key, name, old, new, fault = FAULTS[variant]
        require(key == case.key, "wrong fault input")
        (work/name).write_text(edit((work/name).read_text(), old, new))
    return cmd, {str(p): digest(work/p) for p in paths}


def simulate(work, cmd, case, engine, fault=None):
    result = invoke(work, cmd, "--sim", "pins.jsonl", "--engine", engine, "--batch-size", "67")
    if fault:
        check_fault(result, cmd, case, fault)
        return "detected"
    rows = success(result).splitlines()
    n = len(case.vectors)
    require(len(rows) == n+1, "incomplete pin trace")
    _samples(case, rows[:-1])
    _check(rows[-1], dict(status="ok", engine=engine, samples=n, checked=n), "completion")
    return "passed"


def run(exe, orc, case, variant, quick):
    with TemporaryDirectory(prefix="xumi-math-") as tmp:
        work = Path(tmp)
        cmd, files = prepare(work, exe, case, variant)
        fault = FAULTS[variant][-1] if variant in FAULTS else None
        engines = dict(interpreter=simulate(work, cmd, case, "interpreter", fault))
        if orc:
            engines["orc"] = simulate(work, [orc, *cmd[1:]], case, "orc", fault)
        meta = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
        require(meta["sources"] == files, "input list or hash mismatch")
        graph = {name: {k: v["definition"] for k, v in node["instances"].items()}
                 for name, node in meta["definitions"].items()}
        used = {node["module"].removeprefix("std$math$$") for node in meta["definitions"].values()
                if node["module"].startswith("std$math$$")}
        required = dict(Arithmetic=set(MATH[:4]), Shifts=set(MATH[4:]),
                        Saturate={"XAddCarry", "XSubBorrow"},
                        Alu32={"XAddCarry", "XSubBorrow", "XShift", "XSignedOrder"},
                        Fft4={"XAddCarry", "XSubBorrow"})
        require(used == (set() if variant == "explicit" else required[case.name]), "missing arithmetic")
        costs = {}
        if not quick:
            for target in FORMATS:
                text = success(invoke(work, cmd, "--emit", target))
                require(sha256(text.encode()).hexdigest() == meta["outputs"][target]["sha256"],
                        "inconsistent export")
                costs[target] = replay(work, case, graph, target, text, fault, case.state_bits)
        return dict(samples=len(case.vectors), vectors=digest(work/"pins.jsonl"), engines=engines,
                    graph=sorted(graph), cost=costs, first=list(fault) if fault else None,
                    outputs={key: item["sha256"] for key, item in meta["outputs"].items()})


def boundaries(exe, orc):
    with TemporaryDirectory(prefix="xumi-math-bad-") as tmp:
        work = Path(tmp)
        case = arithmetic_case(127)
        cmd, _ = prepare(work, exe, case, "library")
        errors = {"unbound": refusal(work, cmd[:2], "E_IMPORT", "std.math"),
                  "zero": refusal(work, [*cmd[:-1], "W=0"], "E_PARAM", "positive W")}
        simulate(work, cmd, case, "interpreter")
        if orc:
            errors["orc"] = refusal(work, [orc, *cmd[1:], "--sim", "pins.jsonl", "--engine", "orc"],
                                    "E_TARGET", "129 bits")
        shift = HERE/"Shifts.xum"
        (work/shift).write_bytes((ROOT/shift).read_bytes())
        base = [exe, str(shift), *cmd[2:4], "-P"]
        for param, detail in [("W=65", "W <= 64 failed"), ("N=9", "N <= W failed")]:
            errors[param] = refusal(work, [*base, param], "E_CONSTRAINT", detail)
        errors["N=0"] = refusal(work, [*base, "N=0"], "E_PARAM", "positive N")
        return errors
