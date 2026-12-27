"""Check physical reset, clock and clear routing before flattening the four exports."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...conv.hardware import vectors
from ...conv.hardware.structure import banks, connections, gate_banks, slots
from ...stage7a.runner import check_hierarchy, check_ports, invoke, success
from ...stage7d.measure import digest, version
from ...stage8b.hardware.audit import mapped
from ...stage8b.system_hw.bench import replay
from ...syntax.verify_rtl import run, yosys_read
from . import GRAPH, INPUTS, OUTPUTS, TOP, command

TARGETS = ("sv", "v", "rtlil", "gates")


def check_links(modules, ports, target):
    check_ports(modules[TOP], ports.inputs, ports.outputs)
    check_hierarchy(modules, GRAPH, netlist=True)
    count = 0
    for name, children in GRAPH.items():
        mod = modules[name]
        for child, unit in children.items():
            if unit in ("Quant", "Mul8"):
                continue
            pins = mod["cells"][child]["connections"]
            for key in ("clk", "rst", "clear"):
                if pins[key] != mod["ports"][key]["bits"]:
                    raise ValueError(f"{name}.{child}: disconnected {key}")
            count += 1
    connections(modules[TOP])
    queue = modules["TileQueue"]
    gates = target == "gates"
    names = (gate_banks if gates else banks)(queue)
    slots(queue, names, gates)
    return dict(clock_reset_clear_links=count, banks=names)


def _target(work, binary, case, target):
    cmd = command(work, binary)
    rtl = target in ("sv", "v")
    source = work / (f"input.{target}" if rtl else "input.il")
    source.write_text(success(invoke(work, cmd, "--emit", target)))
    read = yosys_read(target, "input") if rtl else "read_rtlil input.il"
    collect = "proc; memory_share; memory_collect; opt_clean" if rtl else "write_verilog -noattr raw.v"
    script = (f"{read}; hierarchy -check -top {TOP}; design -save original; {collect}; "
              "check -assert; write_json hierarchy.json; design -load original; "
              f"synth -top {TOP} -flatten -noabc; check -assert; scc -expect 0; "
              "select -assert-none t:$mem*; write_json cells.json; write_verilog -noattr netlist.v")
    run(work, "yosys", "-q", "-p", script, timeout=300)
    raw = check_links(json.loads((work/"hierarchy.json").read_bytes())["modules"], case.ports, target)
    flat = json.loads((work/"cells.json").read_bytes())["modules"][TOP]
    check_ports(flat, case.ports.inputs, case.ports.outputs)
    cells = {k: c for k, c in flat["cells"].items() if c["type"] != "$scopeinfo"}
    stats = mapped(dict(cells=cells))
    replay(source if rtl else work/"raw.v", case)
    replay(work/"netlist.v", case)
    print(target, "raw and mapped PASS", stats, flush=True)
    return dict(raw=raw, mapped=stats, sha256=digest(source), observations_per_run=2*len(case.rows)-1)


def verify(binary, rows):
    case = vectors(INPUTS, OUTPUTS, rows)
    case.ports.name = TOP

    def check(target):
        with TemporaryDirectory() as tmp:
            return _target(Path(tmp), binary, case, target)

    with ThreadPoolExecutor(max_workers=2) as jobs:
        return dict(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"),
                    outputs=dict(zip(TARGETS, jobs.map(check, TARGETS))))
