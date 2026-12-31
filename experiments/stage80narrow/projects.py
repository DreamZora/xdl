"""Isolate the contribution of signed narrowing in four projects."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

from experiments.legacy_release import ROOT as V1
from xumi_tools.coverage import require
from ..baselines import fir
from ..holdout import recorded
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke, success, check_hierarchy
from ..stage7d.measure import digest
from ..stage13.replay import simulate
from ..stage13.hardware import logic
from ..stage17 import original, Project, TARGETS, migrate
from ..stage17.check import hardware, inject, sources
from . import HERE

ARMS = ("direct", "only", "group")
TOPS = ("Conv", "Fft4", "Fir5", "Relocate")


def relocate(work, arm):
    path = work/"Relocate.xdl"
    text = (HERE/path.name).read_text()
    children = {}
    if arm != "direct":
        text = text[:text.index("let head")] + (
            "inst clip = XNarrow[W = 13, N = 8](data_in = delta)\n        "+text[text.index("next field"):])
        text = edit(text, "slice(delta, 7, 0)", "clip.low_bits")
        text = edit(text, "issue ? legal", "issue ? !clip.clipped")
        children["clip"] = "XNarrow$W$13$N$8"
    if arm == "group":
        text = text[:text.index("let zero")] + """inst dest = XExtend[W = 12, E = 1](data_in = destination)
        inst base = XExtend[W = 12, E = 1](data_in = pc_after)
        let delta = dest.zero_ext -% base.zero_ext
        """ + text[text.index("inst clip"):]
        children.update(dest="XExtend$W$12$E$1", base="XExtend$W$12$E$1")
    path.write_text(text)
    rows = []
    state = dict(short_ok=0, encoded=0)
    def add(delta, issue=1, rst=0):
        nonlocal state
        pins = dict(pc_after=max(-delta, 0), destination=max(delta, 0), issue=issue, rst=rst)
        before = state
        if rst:
            state = dict(short_ok=0, encoded=0)
        elif issue:
            state = dict(short_ok=int(-128 <= delta <= 127), encoded=delta & 255)
        rows.append((pins, state, before))
    add(127, rst=1)
    add(128)
    add(0, issue=0)
    for delta in range(-4095, 4096):
        add(delta)
    add(-128)
    add(10, issue=0)
    add(10, rst=1)
    old = "issue ? legal" if not children else "issue ? !clip.clipped"
    fault = (path.name, old, "issue ? 1", (2, "after", "short_ok", 0, 1))
    return Project(dict(rst=1, issue=1, pc_after=12, destination=12), dict(encoded=8, short_ok=1),
                   {"Relocate": children}, rows, dict(wrap=fault))


def filter5(work, arm):
    for src in fir.SOURCES:
        (work/Path(src).name).write_bytes((V1/src).read_bytes())
    path = work/"Fir5.xdl"
    graph = deepcopy(fir.GRAPH)
    fault = fir.FAULTS["wrap"]
    if arm != "direct":
        text = path.read_text()
        if arm == "only":
            text = text[:text.index("let high_bits")] + (
                "inst clip = XNarrow[W = 13, N = 8](data_in = cat(bit_at(rounded, 11), rounded))\n\n        "
                + text[text.index("next d1"):])
            text = edit(text, fault[1], "clip.saturated")
        else:
            text = recorded(Path(__file__).resolve().parents[1] / "stage26dsp/fir/Fir5.xdl").decode()
            text = text[text.index("// Signed"):].replace("M.Mul8(", "Mul8(").replace("Num.X", "X")
            graph["Fir5"].update({f"ext{i}": "XExtend$W$16$E$3" for i in range(5)})
            graph["Fir5"]["rounded"] = "XRoundEven$W$19$F$7"
        graph["Fir5"]["clip"] = "XNarrow$W$13$N$8"
        path.write_text(text)
        fault = (path.name, "clip.saturated", "clip.low_bits", fault[3])
    return Project(fir.INPUTS, fir.OUTPUTS, graph, fir.suite()[0], dict(wrap=fault))


def setup(work, top, arm):
    if top in ("Fir5", "Relocate"):
        case = (filter5 if top == "Fir5" else relocate)(work, arm)
        for module in case.graph[top].values():
            if "$" in module:
                case.graph[module] = {}
                name = module.split("$")[0]+".xdl"
                lib = "std" if name.startswith("XRound") else "trial"
                (work/name).write_bytes((V1/"stdlib"/lib/name).read_bytes())
        return case
    case = original(work, top)
    if arm != "direct":
        path = work/("Butterfly8.xdl" if top == "Fft4" else "Quant.xdl")
        old, graph = path.read_text(), deepcopy(case.graph)
        migrate.replace(top, work, case)
        if arm == "only":
            if top == "Fft4":
                path.write_text(old)
                case.graph["Butterfly8"] = graph["Butterfly8"]
            else:
                body = path.read_text()
                path.write_text(old[:old.index("let zero")] + body[body.index("let zero"):])
                del case.graph["Quant"]["extend"]
            (work/"XExtend.xdl").unlink()
            del case.graph[next(k for k in case.graph if k.startswith("XExtend$"))]
    return case


def run(work, top, arm, compiler, orc):
    work.mkdir()
    case = setup(work, top, arm)
    files = sources(work)
    command = [compiler, top+".xdl"]
    for lib in sorted(set(files)-{command[1]}):
        command.extend(["--lib", lib])
    ir = json.loads(success(invoke(work, command, "--emit", "ir")))
    if "definitions" in ir:
        check_hierarchy(ir["definitions"], case.graph)
    else:
        require(case.graph == {top: {}} and ir["module"] == top, "wrong leaf")
    vectors = SimpleNamespace(name=top, outputs=case.outputs, vectors=case.rows)
    (work/"vectors.jsonl").write_text(vectors_text(vectors))
    engines = dict(interpreter=simulate(work, command, "interpreter", vectors, None))
    if top == "Conv":
        err = invoke(work, [orc, *command[1:]], "--engine", "orc", "--sim", "vectors.jsonl")
        require(err.returncode == 1 and not err.stdout and "E_TARGET" in err.stderr
                and "memory" in err.stderr, err.stderr)
        engines["orc"] = "E_TARGET"
    else:
        engines["orc"] = simulate(work, [orc, *command[1:]], "orc", vectors, None)
    fault = inject(work, command, case, "wrap")
    require(files == sources(work), "mutation leaked")
    ports = SimpleNamespace(name=top, inputs=dict(clk=1, **case.inputs), outputs=case.outputs)

    def build(fmt):
        result = hardware(work, command, case, ports, fmt)
        flat = json.loads((work/fmt/"mapped.json").read_bytes())["modules"][top]
        result.update(logic(flat))
        return result

    with ThreadPoolExecutor(4) as pool:
        costs = dict(zip(TARGETS, pool.map(build, TARGETS), strict=True))
    print(top, arm, len(case.rows), flush=True)
    return dict(sources=files, vectors=digest(work/"vectors.jsonl"), samples=len(case.rows),
                engines=engines, fault=fault, hardware=costs)


def projects(compiler, orc, out):
    def one(top):
        return {arm: run(out/(top+"-"+arm), top, arm, compiler, orc) for arm in ARMS}
    with ThreadPoolExecutor(4) as pool:
        return dict(zip(TOPS, pool.map(one, TOPS), strict=True))
