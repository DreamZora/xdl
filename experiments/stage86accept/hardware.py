"""Verify each emitted file and replay the serial pins before and after synthesis."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage7a.runner import check_hierarchy, check_ports
from ..stage8c import bench
from ..stage8c.hardware import FILES
from ..syntax.verify_rtl import check_language, run, yosys_read
from . import command, reference


def emit(compiler, project, work):
    args = command(compiler)
    path = work / "netmap.json"
    run(project, *args, "--emit", "netmap", "-o", path)
    mapping = json.loads(path.read_bytes())
    verify = ["--verify-map", path]
    for fmt, filename in FILES.items():
        output = work / filename
        run(project, *args, "--emit", fmt, "-o", output)
        require(digest(output) == mapping["outputs"][fmt]["sha256"], fmt)
        verify.extend(["--verify-" + fmt, output])
    checked = json.loads(run(project, *args, *verify))
    require(checked == dict(ok=True, top="SerialPort", verified=["map", *sorted(FILES)]), checked)
    return mapping


def replay(work, design, events, file):
    dialect = "-g2012" if file.endswith(".sv") else "-g2001"
    run(work, "iverilog", dialect, "-s", "tb", "-o", "sim", file, "bench.v")
    # Skip only the uninitialized output before the very first reset edge.
    first, _, trace = run(work, "vvp", "sim").partition("\n")
    require(len(first) == sum(design.outputs.values()) and set(first) <= set("01xz"), first)
    diff = bench.compare(design, events[1:], trace)
    if diff:
        n, pin, want, got = diff
        phase = "after" if n % 2 else "before"
        raise ValueError(f"{file} sample {n//2 + 1} {phase} {pin}: expected {want}, got {got}")
    return sha256(trace.encode()).hexdigest()


def hardware(work, design, events, mapping, fmt):
    if fmt in ("v", "sv"):
        check_language(work, fmt)
        load, raw, convert = yosys_read(fmt) + "; proc", FILES[fmt], ""
    else:
        load, raw = "read_rtlil " + FILES[fmt], "raw.v"
        convert = "write_verilog -noattr raw.v; "
    run(work, "yosys", "-qp", f"{load}; hierarchy -check -top SerialPort; check -assert; "
        f"write_json raw.json; {convert}synth -top SerialPort -flatten -noabc; check -assert; "
        "scc -expect 0; select -assert-none t:$mem*; write_json mapped.json; "
        "write_verilog -noattr mapped.v")
    modules = json.loads((work / "raw.json").read_bytes())["modules"]
    graph = {k: {n: i["definition"] for n, i in unit["instances"].items()}
             for k, unit in mapping["definitions"].items()}
    check_hierarchy(modules, graph, netlist=True)
    state = sum(len(cell["connections"]["Q"]) for name in mapping["paths"].values()
                for cell in modules[name]["cells"].values() if "dff" in cell["type"].lower())
    require(state == 21, (fmt, state))
    mapped = json.loads((work / "mapped.json").read_bytes())["modules"]
    require(set(mapped) == {design.top}, mapped.keys())
    for units in (modules, mapped):
        check_ports(units[design.top], design.inputs, design.outputs)
    unit = mapped[design.top]
    cells = Counter()
    flops = 0
    for cell in unit["cells"].values():
        kind = cell["type"]
        if kind == "$scopeinfo":
            continue
        require("LATCH" not in kind, kind)
        cells[kind] += 1
        if "DFF" in kind:
            pins = cell["connections"]
            require(pins["C"] == unit["ports"]["clk"]["bits"] and len(pins["Q"]) == 1, kind)
            flops += 1
    trace = replay(work, design, events, raw)
    require(trace == replay(work, design, events, "mapped.v"), fmt)
    return dict(source=digest(work / FILES[fmt]), mapped=digest(work / "mapped.v"), trace=trace,
                state_bits=state, flops=flops, combinational=sum(cells.values()) - flops, cells=cells)


def check(compiler: Path, project: Path, mode: str, work: Path) -> dict:
    require(mode in ("initial", "modified", "disabled"), mode)
    inputs = dict(clk=1, rst=1, tick=1, request_a=1, byte_a=8, request_b=1, byte_b=8)
    if mode != "initial":
        inputs["service"] = 1
    design = SimpleNamespace(name=mode, top="SerialPort", inputs=inputs,
                             outputs=dict(loaded=2, retired=2, owner=2, line=1))
    events, previous = [], None
    for row in reference().vectors(mode):
        events.append((dict(row["inputs"], clk=0), previous))
        previous = row["expect"]
        events.append((dict(row["inputs"], clk=1), previous))
    require(len(events) == 20202, "incomplete reference")
    bench.prepare(work, design, events)
    mapping = emit(compiler, project, work)
    outputs = {fmt: hardware(work, design, events, mapping, fmt) for fmt in FILES}
    require(len({row["trace"] for row in outputs.values()}) == 1, "different hardware traces")
    return dict(samples=10101, before=10100, after=10101, stimulus=digest(work / "events.bin"),
                netmap=digest(work / "netmap.json"), outputs=outputs)
