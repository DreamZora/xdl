"""Replay every defined output pin. A missing idle value is a mismatch."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from xumi_tools.trace import Graph, mismatch
from ..baselines.runner import check_fault
from ..conv.audit import digest
from ..conv.hardware.structure import banks, gate_banks, slots
from ..evidence import read_json
from ..r8.__main__ import run as replay_r8
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..stage7d.measure import digest as file_hash
from ..stage8b.hardware.audit import direct, mapped, shape
from ..stage8b.storage.oracle import Case
from ..stage8b.system_hw.bench import replay
from ..syntax.verify_rtl import run, yosys_read
from . import REVISION, SAMPLES, TARGETS, original


def sources(work):
    return {p.name: file_hash(p) for p in sorted(work.glob("*.xdl"))}


def checked_rows(case, rows):
    text = vectors_text(SimpleNamespace(vectors=rows))
    if not rows[0][0]["rst"] or any(before is None for _, _, before in rows[1:]):
        raise ValueError("missing reset or before-edge values")
    for pins, after, before in rows:
        if pins.keys() != case.inputs.keys() or after.keys() != case.outputs.keys() or (
                before is not None and before.keys() != case.outputs.keys()):
            raise ValueError("incomplete pin observation")
    return text


def trace_failure(work, cmd, message, file, line):
    ir = json.loads(success(invoke(work, cmd, "--emit", "ir")))
    netmap = json.loads(success(invoke(work, cmd, "--emit", "netmap", timeout=90)))
    graph = Graph(ir, netmap)
    found = graph.trace(**mismatch(message), history=3, limit=4096)
    rows = found["rows"]
    hits = [r for r in rows if r.get("driver", {}).get("file") == file and r["driver"]["line"] == line]
    first = None
    if hits:
        first = {k: hits[0][k] for k in ("path", "sample", "phase", "bits")}
    return dict(driver_line=first, candidates=len(rows), stopped=found["stopped"])


def inject(work, cmd, case, name):
    file, old, new, fault = case.faults[name]
    rows = case.mixed if name == "early_finish" else case.rows
    n, phase, pin, expected, actual = fault
    if rows[n-1][1 if phase == "after" else 2][pin] != expected or expected == actual:
        raise ValueError(f"inconsistent first difference for {file} {fault}")
    vectors = SimpleNamespace(vectors=rows[:n])
    (work / "fault.jsonl").write_text(checked_rows(case, vectors.vectors))
    source = work / file
    text = source.read_text()
    changed = edit(text, old, new)
    line = text[:text.index(old)].count("\n") + 1
    try:
        source.write_text(changed)
        proc = invoke(work, cmd, "--sim", "fault.jsonl", "--batch-size", "64", timeout=60)
        diagnostic = check_fault(proc, cmd, vectors, fault)
        trace = trace_failure(work, cmd, proc.stderr, file, line)
        return dict(first=list(fault), file=file, line=line, diagnostic=diagnostic, trace=trace)
    finally:
        source.write_text(text)


def hardware(folder, cmd, case, ports, target):
    code = success(invoke(folder, cmd, "--emit", target, timeout=90)).encode()
    work = folder / target
    work.mkdir()
    rtl = target in ("sv", "v")
    source = work / (f"input.{target}" if rtl else "input.il")
    source.write_bytes(code)
    read = yosys_read(target, "input") if rtl else "read_rtlil input.il"
    collect = "proc; memory_share; memory_collect; opt_clean" if rtl else "write_verilog -noattr raw.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {ports.name}; design -save source; {collect}; "
        "check -assert; write_json raw.json; design -load source; "
        f"synth -top {ports.name} -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v", timeout=300)
    modules = json.loads((work / "raw.json").read_bytes())["modules"]
    check_hierarchy(modules, case.graph, netlist=True)
    check_ports(modules[ports.name], ports.inputs, ports.outputs)
    if ports.name == "Conv":
        queue = modules[case.graph[ports.name]["queue"]]
        names = (gate_banks if target == "gates" else banks)(queue)
        slots(queue, names, target == "gates")
    if ports.name == "BufferedRle":
        queue = modules[case.graph[ports.name]["queue"]]
        memory = Case("fifo", 17, 3)
        if not rtl:
            direct(memory, target, queue)
        elif shape(memory, queue):
            raise ValueError("expected an asynchronous FIFO read")
    flat = json.loads((work / "mapped.json").read_bytes())["modules"][ports.name]
    check_ports(flat, ports.inputs, ports.outputs)
    counts = mapped(dict(cells={k: c for k, c in flat["cells"].items() if c["type"] != "$scopeinfo"}))
    if not rtl:
        run(work, "iverilog", "-g2001", "-tnull", "raw.v", timeout=240)
    run(work, "iverilog", "-g2001", "-tnull", "mapped.v", timeout=240)
    bench = SimpleNamespace(ports=ports, rows=case.rows)
    replay(source if rtl else work / "raw.v", bench)
    replay(work / "mapped.v", bench)
    return dict(sha256=sha256(code).hexdigest(), bytes=len(code), **counts)


def project(compiler, top, rewrite, workers=1, *, historical=False, package=None):
    with TemporaryDirectory(prefix="xumi-17-") as folder:
        work = Path(folder)
        case = original(work, top)
        if len(case.rows) != SAMPLES[top]:
            raise ValueError(f"{top}: incomplete workload")
        changes = None
        if rewrite:
            from .migrate import replace
            changes = replace(top, work, case, historical=historical)
        if package:
            changes = package(work, top, case)
        files = sources(work)
        main = top + ".xdl"
        cmd = [compiler, main]
        if not package:
            for name in sorted(files.keys() - {main}):
                cmd.extend(("--lib", name))
        ir = json.loads(success(invoke(work, cmd, "--emit", "ir")))
        check_hierarchy(ir["definitions"], case.graph)
        ports = SimpleNamespace(name=top, inputs=dict(clk=1, **case.inputs), outputs=case.outputs)
        vectors = checked_rows(case, case.rows)
        (work / "rows.jsonl").write_text(vectors_text(SimpleNamespace(vectors=case.rows), checks=False))
        raw = success(invoke(work, cmd, "--sim", "rows.jsonl", "--batch-size", "64", timeout=90))
        verify_trace(SimpleNamespace(vectors=case.rows), raw, checks=False)
        tests = {name: inject(work, cmd, case, name) for name in case.faults}
        if sources(work) != files:
            raise ValueError("a mutation leaked into the hardware comparison")
        print(top, "trial" if rewrite else "original", len(case.rows), "samples + faults", flush=True)
        with ThreadPoolExecutor(max_workers=workers if top == "Conv" else 1) as pool:
            tasks = {t: pool.submit(hardware, work, cmd, case, ports, t) for t in TARGETS}
            hw = {t: task.result() for t, task in tasks.items()}
        return dict(samples=len(case.rows), inputs=ports.inputs, outputs=ports.outputs,
                    vectors=sha256(vectors.encode()).hexdigest(), pins=sha256(raw.encode()).hexdigest(),
                    sources=files, migration=changes, faults=tests, hardware=hw)


def regression(compiler):
    with TemporaryDirectory(prefix="xumi-17-r8-") as folder:
        work = Path(folder)
        data = replay_r8(compiler, None, work)
        traces = {k: file_hash(work / k / "events.jsonl") for k in ("handoff", "off", "paused")}
    pinned = read_json(REVISION, "experiments/r8/results.json")
    del pinned["engines"]["orc"]
    if digest(data) != digest(pinned):
        raise ValueError("R8 differs from the archived interpreter, session or pin results")
    faults = [row for row in data["edits"] if "rejected" in row]
    return dict(report=digest(data), events=traces, edits=len(data["edits"]), faults=faults)
