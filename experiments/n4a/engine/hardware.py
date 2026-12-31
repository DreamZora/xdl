"""Check every collected input and output memory plus both array queue slots."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...conv.hardware.structure import banks, gate_banks, slots
from ...stage7a.runner import check_hierarchy, check_ports, invoke, success
from ...stage7d.measure import digest
from ...stage8b.hardware.audit import mapped, shape
from ...stage8b.system_hw.bench import bench, compare
from ...syntax.check import packed
from ...syntax.verify_rtl import check_language, run, yosys_read
from . import GRAPH, INPUTS, OUTPUTS

BANKS = {"pixels": (48, 32), "weights": (34, 32), "results": (175, 40)}
TARGETS = ("sv", "v", "rtlil", "gates")


def check_storage(module, gates):
    cells = module["cells"]
    memories = {k: c for k, c in cells.items() if c["type"].startswith("$mem")}
    if gates:
        if memories:
            raise ValueError("gate netlist contains unlowered memories")
        unused = set()
        for cell in cells.values():
            if cell["type"] == "$_DFFE_PP_":
                p = cell["connections"]
                if p["C"] != module["ports"]["clk"]["bits"]:
                    raise ValueError("wrong RAM clock")
                unused.add(p["Q"][0])
        for name, (depth, width) in BANKS.items():
            for i in range(depth):
                wire = module["netnames"][f"xumi${name}${i}"]
                bits = set(wire["bits"])
                if len(bits) != width or not bits <= unused or "init" in wire["attributes"]:
                    raise ValueError(f"{name}[{i}]: aliased, missing or initialized state")
                unused -= bits
        if unused:
            raise ValueError("unaccounted RAM flops")
    else:
        if len(memories) != 3:
            raise ValueError(f"expected three memories, got {list(memories)}")
        for name, (depth, width) in BANKS.items():
            cell, = (c for c in memories.values() if c["parameters"]["MEMID"].lstrip("\\") == name)
            if shape(SimpleNamespace(width=width, depth=depth), dict(ports=module["ports"], cells={name: cell})):
                raise ValueError(f"{name}: expected combinational read")
    return sum(depth*width for depth, width in BANKS.values())


def inventory(modules, ports, target, graph):
    check_hierarchy(modules, graph, netlist=True)
    check_ports(modules[ports.name], ports.inputs, ports.outputs)
    engine = modules["ConvEngine"]
    layer = engine["cells"]["layer"]["connections"]
    for pin in ("clk", "rst", "clear"):
        if layer[pin] != engine["ports"][pin]["bits"]:
            raise ValueError(f"wrong ReConv.{pin} binding")
    queue = modules["TileQueue"]
    gates = target == "gates"
    names = (gate_banks if gates else banks)(queue)
    slots(queue, names, gates)
    return dict(engine_bits=check_storage(engine, gates), queue=names, definitions=len(modules))


def replay(path, case):
    """Use the full 8b comparison, allowing for large gate netlists on shared hosts."""
    work = path.parent
    if path.stem == "input":
        check_language(work, path.suffix[1:], path.stem)
    inputs, testbench = bench(case.ports, len(case.rows))
    (work/"tb.v").write_text(testbench)
    (work/"pins.bin").write_text("".join(packed(inputs, row[0])+"\n" for row in case.rows))
    language = "-g2012" if path.suffix == ".sv" else "-g2001"
    run(work, "iverilog", language, "-s", "tb", "-o", "sim", path.name, "tb.v", timeout=1200)
    compare(case, run(work, "vvp", "sim", timeout=1800))


def verify(work, command, rows, jobs, *, top="ConvEngine", inputs=INPUTS, outputs=OUTPUTS, graph=GRAPH):
    ports = SimpleNamespace(name=top, inputs=dict(clk=1, **inputs), outputs=outputs)
    case = SimpleNamespace(rows=rows, ports=ports)

    def target(kind):
        rtl = kind in ("sv", "v")
        with TemporaryDirectory(dir=work) as temp:
            path = Path(temp)
            source = path / (f"input.{kind}" if rtl else "input.il")
            source.write_text(success(invoke(work, command, "--emit", kind, timeout=120)))
            read = yosys_read(kind, "input") if rtl else "read_rtlil input.il"
            collect = "proc; memory_share; memory_collect; opt_clean" if rtl else "write_verilog -noattr raw.v"
            script = (f"{read}; hierarchy -check -top {top}; design -save original; {collect}; "
                      "check -assert; write_json hierarchy.json; design -load original; "
                      f"synth -top {top} -flatten -noabc; check -assert; scc -expect 0; "
                      "select -assert-none t:$mem*; write_json flat.json; write_verilog -noattr mapped.v")
            run(path, "yosys", "-q", "-p", script, timeout=600)
            raw = inventory(json.loads((path/"hierarchy.json").read_bytes())["modules"], ports, kind, graph)
            flat = json.loads((path/"flat.json").read_bytes())["modules"][ports.name]
            check_ports(flat, ports.inputs, ports.outputs)
            cells = {k: c for k, c in flat["cells"].items() if c["type"] != "$scopeinfo"}
            stats = mapped(dict(cells=cells))
            replay(source if rtl else path/"raw.v", case)
            replay(path/"mapped.v", case)
            print(kind, "raw + mapped PASS", stats, flush=True)
            return dict(raw=raw, mapped=stats, sha256=digest(source), observations_per_run=2*len(rows)-1)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return dict(zip(TARGETS, pool.map(target, TARGETS)))
