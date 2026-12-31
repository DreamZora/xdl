"""Cross-check the two callers before and after generic synthesis."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import subprocess
from types import SimpleNamespace

from experiments.conv import project
from experiments.conv.hardware.structure import GRAPH, banks, gate_banks, slots
from experiments.conv.oracle import corpus
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage7a.runner import check_hierarchy, check_ports
from experiments.stage8b.system_hw.bench import replay
from experiments.stage13.hardware import logic
from experiments.stage78lang.replay import digest, require
from experiments.syntax.verify_rtl import run

from . import FORMATS, HISTORY, quant, transmitter, uart_rows


def execute(work, command, *args, notices=()):
    job = subprocess.run([*command, *args], cwd=work, text=True, capture_output=True, timeout=120)
    require(job.returncode == 0, (args, job.stderr[:500]))
    lines = job.stderr.splitlines()
    require(len(lines) == len(notices) and all(
        "NOTICE N_UNVERIFIED_PARAMS: " + member + " " in line
        for member, line in zip(notices, lines, strict=True)), (notices, lines))
    return job.stdout


def setup(work, name, arm):
    notices = ()
    if name == "Conv":
        project.stage_sources(work)
        (work / "Quant.xdl").write_text(quant(arm))
        graph = deepcopy(GRAPH)
        if arm != "original":
            w = 26 if arm == "narrow" else 27
            graph["Quant"]["limit"] = f"std$numeric$$XNarrow$W${w}$N$8"
            graph[graph["Quant"]["limit"]] = {}
            notices = ("std.numeric.XNarrow",)
        if arm == "library":
            graph["Quant"]["quant"] = "std$numeric$$XRoundEven$W$34$F$8"
            graph[graph["Quant"]["quant"]] = {}
        ports = SimpleNamespace(name=name, inputs=dict(clk=1, **project.INPUTS), outputs=project.OUTPUTS)
        rows = [(r["inputs"], r["after"], r["before"]) for r in corpus()[0]]
        require(len(rows) == 6770, "incomplete Conv oracle")
    else:
        (work / "Fifo2.xdl").write_bytes((HISTORY / "examples/fifo2/next.xdl").read_bytes())
        (work / "MeterTx.xdl").write_text(transmitter(arm))
        graph = dict(MeterTx=dict(queue="Fifo2$W$8"))
        graph["Fifo2$W$8"] = {}
        if arm == "library":
            graph["MeterTx"]["estimate"] = "std$numeric$$XRoundEven$W$10$F$3"
            graph[graph["MeterTx"]["estimate"]] = {}
        ports = SimpleNamespace(name=name, inputs=dict(clk=1, rst=1, valid_in=1, data_in=8, elapsed=9),
                                outputs=dict(ready_in=1, tx=1, interval=7, inexact=1))
        rows = list(uart_rows())
    return SimpleNamespace(graph=graph, ports=ports, rows=rows, vectors=rows, notices=notices)


def emit_and_replay(work, cmd, case, fmt):
    folder = work / fmt
    folder.mkdir()
    source = folder / ("input." + fmt)
    source.write_text(execute(work, cmd, "--emit", fmt, notices=case.notices))
    top = case.ports.name
    rtl = fmt in ("v", "sv")
    collect = "proc; memory_share; memory_collect; opt_clean" if rtl else "write_verilog -noattr raw.v"
    run(folder, "yosys", "-q", "-p",
        f"{FORMATS[fmt]} {source.name}; hierarchy -check -top {top}; design -save input; "
        f"{collect}; check -assert; write_json raw.json; design -load input; "
        f"synth -top {top} -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json flat.json; write_verilog -noattr flat.v", timeout=300)
    graph = json.loads((folder / "raw.json").read_bytes())["modules"]
    check_hierarchy(graph, case.graph, netlist=True)
    check_ports(graph[top], case.ports.inputs, case.ports.outputs)
    if top == "Conv":
        queue = graph["TileQueue"]
        names = (gate_banks if fmt == "gates" else banks)(queue)
        slots(queue, names, fmt == "gates")
    flat = json.loads((folder / "flat.json").read_bytes())["modules"][top]
    check_ports(flat, case.ports.inputs, case.ports.outputs)
    replay(source if rtl else folder / "raw.v", case)
    replay(folder / "flat.v", case)
    return logic(flat)


def command(work, exe, root, name, arm):
    cmd = [exe, name + ".xdl"]
    for path in sorted(work.glob("*.xdl")):
        if path.stem != name:
            cmd.extend(["--lib", path.name])
    if arm != "original" and not (name == "MeterTx" and arm == "manual"):
        cmd.extend(["--library-root", root])
    return cmd


def evaluate(work, exe, root, name, arm):
    work.mkdir()
    case = setup(work, name, arm)
    cmd = command(work, exe, root, name, arm)
    ir = json.loads(execute(work, cmd, "--emit", "ir", notices=case.notices))
    check_hierarchy(ir["definitions"], case.graph)
    vectors = work / "vectors.jsonl"
    vectors.write_text(vectors_text(case))
    output = execute(work, cmd, "--sim", vectors.name, "--batch-size", "64", notices=case.notices)
    verify_trace(case, output)
    sources = {p.name: digest(p) for p in sorted(work.glob("*.xdl"))}
    with ThreadPoolExecutor(4) as workers:
        hardware = dict(zip(FORMATS, workers.map(
            lambda fmt: emit_and_replay(work, cmd, case, fmt), FORMATS), strict=True))
    print(name, arm, len(case.rows), hardware, flush=True)
    return dict(vectors=digest(vectors), samples=len(case.rows), files=sources, hardware=hardware)
