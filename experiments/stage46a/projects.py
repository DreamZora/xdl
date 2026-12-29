"""Ordinary library imports. Each build runs in its own working directory."""
from dataclasses import replace
import json
from pathlib import Path

from experiments.legacy_release import source as v1_source
from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest
from ..stage22.project import definition, refusal
from ..syntax.verify_rtl import ROOT
from .oracle import PARAMS

STD = Path("stdlib/std")
IMPORT = "import std.queues as Q\n\n"
BIND = ["--library", "std.queues=stdlib/std/queues.xdl"]
FILES = [STD / f"{x}.xdl" for x in ("queues", *PARAMS)]
FAULTS = {
    "XSyncFifo": ("read_new", "read_old", (2, "after", "data_out", 1, None)),
    "XSkid": ("capture ? data_in", "capture ? 0", (2, "after", "data_out", 1, 0)),
    "XFork2": ("push | hold_a", "push | hold_b", (3, "after", "valid_a", 0, 1)),
    "XJoin2": ("? valid_a : full_a", "? valid_a : 0", (3, "after", "ready_a", 0, 1)),
    "XDelay": ("advance ?", "1 ?", (3, "after", "data_out", 1, 0)),
}


def probe(case):
    def pin(name, width):
        if name == "clk":
            return "clock"
        return f"uint[{width}]" if name.startswith("data_") or name == "used" else "bit"

    inputs = [f"in {k}: {pin(k, v)}" for k, v in case.inputs.items()]
    outputs = [f"out {k}: {pin(k, v)}" for k, v in case.outputs.items()]
    pins = ", ".join(inputs + outputs)
    params = ", ".join(f"{k} = {v}" for k, v in case.params.items())
    conns = ", ".join(f"{k} = {k}" for k in case.inputs)
    drives = "\n".join(f"        drive {k} = unit.{k}" for k in case.outputs)
    return IMPORT + f"""module Probe({pins}) {{
    sync rising(clk) reset high(rst) {{
        inst unit = Q.{case.name}[{params}]({conns})
{drives}
    }}
}}
"""


def project(work, binary, case, variant):
    deps, children, files = [], {}, []
    if case.name in PARAMS:
        text = probe(case)
        children["unit"] = definition("queues", case.name, **case.params)
        case = replace(case, name="Probe")
    elif case.name == "SampleTap":
        text = (ROOT / "experiments/stage46a/SampleTap.xdl").read_text()
        children = dict(skid=definition("queues", "XSkid", W=8),
                        pair=definition("queues", "XJoin2", A=8, B=8),
                        queue=definition("queues", "XSyncFifo", W=16, D=3),
                        tap=definition("queues", "XFork2", W=16),
                        delay=definition("queues", "XDelay", W=8, N=2))
    elif case.name == "UartTx":
        text = (ROOT / "examples/uart/UartTx.xdl").read_text()
        if variant == "base":
            deps.append(Path("examples/fifo2/next.xdl"))
            children["queue"] = "Fifo2$W$8"
        else:
            text = IMPORT + edit(text, "Fifo2[W = 8]", "Q.XSyncFifo[W = 8, D = 2]")
            children["queue"] = definition("queues", "XSyncFifo", W=8, D=2)
    elif case.name == "BufferedRle":
        text = (ROOT / "examples/rle_fifo/BufferedRle.xdl").read_text()
        deps.append(Path("examples/rle/Rle.xdl"))
        children["encoder"] = "Rle"
        if variant == "base":
            deps.append(Path("examples/storage/fifo.xdl"))
            children["queue"] = "Fifo$W$17$D$3"
        else:
            text = IMPORT + edit(text, "queue = Fifo[", "queue = Q.XSyncFifo[")
            children["queue"] = definition("queues", "XSyncFifo", W=17, D=3)
    else:
        raise ValueError(case.name)

    top = case.name + ".xdl"
    (work / top).write_text(text)
    cmd = [binary, top]
    for path in deps:
        cmd.extend(["--lib", str(path)])
    if variant != "base":
        files.extend(FILES)
        cmd.extend(BIND)
    for path in deps + files:
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_bytes(v1_source(path).read_bytes())
    graph = {case.name: children, **{v: {} for v in children.values()}}
    return case, cmd, graph, [top, *deps, *files]


def audit(work, cmd, case, graph, paths):
    text = success(invoke(work, cmd, "--emit", "netmap"))
    (work / "map.json").write_text(text)
    netmap = json.loads(text)
    check_hierarchy(netmap["definitions"], graph)
    expected = {case.name: case.name, **{f"{case.name}.{k}": v for k, v in graph[case.name].items()}}
    require(netmap["paths"] == expected, "instance paths")
    sources = {str(p): digest(work / p) for p in paths}
    require(netmap["sources"] == sources, "source file inventory")
    for child in graph[case.name].values():
        if child.startswith("std$"):
            local, *params = child.split("$$")[1].split("$")
            entry = netmap["definitions"][child]
            require(entry["source"] == str(STD / (local + ".xdl")), child)
            typed = dict(zip(params[::2], map(int, params[1::2]), strict=True))
            require(entry["parameters"] == typed, f"{child} parameters")
    return sources


def boundaries(work, binary, tap):
    case, cmd, graph, paths = project(work, binary, tap, "library")
    audit(work, cmd, case, graph, paths)
    errors = {"unbound": refusal(work, cmd[:2], "E_IMPORT", "std.queues")}
    for name, options in PARAMS.items():
        for param in options[0]:
            path = STD / (name + ".xdl")
            errors[f"{name}.{param}"] = refusal(work, [binary, str(path), "-P", param+"=0"],
                                                 "E_PARAM", "positive "+param)
        path = work / STD / (name + ".xdl")
        original = path.read_text()
        path.write_text("// moved\n" + original)
        errors[name+".stale"] = refusal(work, [*cmd, "--verify-map", "map.json"],
                                         "E_STALE_MAP", name+".xdl")
        path.write_text(original)
        success(invoke(work, cmd, "--verify-map", "map.json"))
    return errors
