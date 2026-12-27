"""Run each specialization in isolation with identical pins across all engines."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..stage22.hardware import FORMATS
from .hardware import replay
from ..stage22.project import definition, refusal
from ..stage46d.runner import simulate
from ..syntax.verify_rtl import ROOT
from . import cases

HERE = Path(__file__).resolve().parent
LIB = HERE / "library/words.xdl"
if not LIB.exists():
    LIB = ROOT / "stdlib/std/words.xdl"
MEMBERS = ("XWideShift", "XWindow", "XRotate")
FAULTS = {
    "fill": ("XWideShift_W17_K5", "XWideShift", "arithmetic & bit_at", "!arithmetic & bit_at",
             (1, "after", "right", 98304, 32768)),
    "high": ("XRotate_W17_K129", "XRotate", "drive valid = ok", "drive valid = slice(amount, 4, 0) <= W - 1",
             (1, "after", "valid", 0, 1)),
    "partial": ("XWindow_W17_N5_K5", "XWindow", "drive updated = ok ?", "drive updated = 1 ?",
                (1, "after", "updated", 131071, 8191)),
    "meter": ("CircularMeter_W17_N5", "CircularMeter", "arithmetic = 1", "arithmetic = 0",
              (1, "after", "corrected", 131071, 131063)),
    "direction": ("DispatchRing_W17", "DispatchRing", "offered & slots.left", "offered & slots.right",
                  (3, "before", "grant", 65536, 0)),
}


def jobs():
    for case in cases():
        yield case, "library"
        w = case.params["W"]
        if case.name == "XWideShift" and w <= 64 and case.params["K"] == w.bit_length():
            yield case, "prior"
        if case.name not in MEMBERS:
            yield case, "explicit"
        for tag, (key, *_) in FAULTS.items():
            if case.key == key:
                yield case, tag


def expected_graph(case, variant):
    children = {}
    if case.name not in MEMBERS and variant not in ("explicit", "prior"):
        w = case.params["W"]
        n = case.params.get("N", 1)
        window = definition("words", "XWindow", W=w, N=n, K=w.bit_length())
        rotate = definition("words", "XRotate", W=w, K=w.bit_length())
        if case.name == "CircularMeter":
            scale = definition("words", "XWideShift", W=n, K=n.bit_length())
            children = dict(align=rotate, field=window, scale=scale, restore=rotate)
        else:
            blocked = definition("words", "XWideShift", W=w, K=w.bit_length())
            children = dict(update=window, slots=rotate, blocked=blocked)
    return {case.name: children, **{child: {} for child in children.values()}}


def evaluate(work, case, variant, compiler, orc, library, quick):
    if variant == "prior":
        case = replace(case, name="XShift", params={"W": case.params["W"]})
    top = case.name + ".xdl"
    cmd, paths = [compiler, top], []
    if case.name in MEMBERS:
        paths.append(library.parent / top)
    elif variant == "prior":
        paths.append(ROOT / "stdlib/std" / top)
    elif variant == "explicit":
        paths.append(HERE / "explicit" / top)
    else:
        paths.extend([HERE / top, library, *(library.parent/(n+".xdl") for n in MEMBERS)])
        cmd.extend(["--library", f"std.words={library.name}"])
    for f in paths:
        (work / f.name).write_bytes(f.read_bytes())
    for name, value in case.params.items():
        cmd.extend(["-P", f"{name}={value}"])
    fault = None
    if variant in FAULTS:
        _, name, old, new, fault = FAULTS[variant]
        path = work / (name+".xdl")
        path.write_text(edit(path.read_text(), old, new))
    files = {p.name: digest(work/p.name) for p in paths}
    (work / "pins.jsonl").write_text(vectors_text(case))
    engines = dict(interpreter=simulate(work, cmd, case, "interpreter", fault))
    width = max(case.inputs.values())
    if variant == "explicit":
        width = max(width, 2 * case.params["W"])
    jit = [orc, *cmd[1:]]
    if width > 128:
        engines["orc"] = refusal(work, [*jit, "--engine", "orc", "--sim", "pins.jsonl"],
                                 "E_TARGET", f"up to 128 bits, got {width} bits")
    else:
        engines["orc"] = simulate(work, jit, case, "orc", fault)
    meta = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
    require(meta["sources"] == files, "unverified source")
    graph = expected_graph(case, variant)
    actual = {n: {k: v["definition"] for k, v in node["instances"].items()}
              for n, node in meta["definitions"].items()}
    require(actual == graph, f"missing specialization {actual} vs {graph}")
    hashes = {fmt: row["sha256"] for fmt, row in meta["outputs"].items()}
    cost = {}
    if not quick:
        for fmt in FORMATS:
            text = success(invoke(work, cmd, "--emit", fmt))
            require(sha256(text.encode()).hexdigest() == hashes[fmt], "stale output")
            cost[fmt] = replay(work, case, graph, fmt, text, fault, case.state_bits)
    return dict(samples=len(case.vectors), vectors=digest(work/"pins.jsonl"), outputs=hashes,
                files=files, engines=engines, first=list(fault) if fault else None, cost=cost)


def run(job, compiler, orc, library, quick):
    case, variant = job
    with TemporaryDirectory(prefix="xdl-48e-") as tmp:
        key = case.key + "/" + variant
        result = evaluate(Path(tmp), case, variant, compiler, orc, library, quick)
        print(key, result["samples"], result["engines"]["orc"], flush=True)
        return key, result


def boundaries(compiler, library):
    items = [
        ("XShift", "W=65", "W <= 64 failed"),
        ("XRotate", "W=65 K=6", "K >= bits(W - 1) failed"),
        ("XWindow", "W=65 N=1 K=6", "K >= bits(W - N) failed"),
        ("XWindow", "W=17 N=18", "N <= W failed"),
    ]
    results = {}
    for name, args, message in items:
        work = ROOT / "stdlib/std" if name == "XShift" else library.parent
        params = [arg for pair in args.split() for arg in ("-P", pair)]
        results[name+" "+args] = refusal(work, [compiler, name+".xdl", *params], "E_CONSTRAINT", message)
    return results
