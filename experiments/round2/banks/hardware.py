"""Inspect hierarchy before flattening, count the resulting generic cells and replay."""
from collections import Counter
import json

from ...stage7a.runner import check_hierarchy, check_ports
from ...stage8a.small import ALLOWED
from ...stage8b.hardware.audit import direct, flops, mapped, module_for, shape
from ...stage8b.hardware.runner import replay as replay_pair
from ...stage8b.storage.oracle import Case
from ...syntax.verify_rtl import check_language, run, write_dut, yosys_read
from . import LEAF


def inspect(group, target, modules):
    check_hierarchy(modules, group.topology, netlist=True)
    top, leaf = modules[group.top], modules[LEAF]
    case = Case("read_old", 8, 3)
    for spec, mod in ((group, top), (case, leaf)):
        inputs, outputs = spec.ports
        check_ports(mod, dict(clk=1, **inputs), outputs)
        if mod.get("memories"):
            raise ValueError("uncollected memory")
    if target in ALLOWED:
        direct(case, target, leaf)
    elif shape(case, leaf) or flops(leaf["cells"].values()) != 8:
        raise ValueError("expected a separate 8-bit registered read port")
    logic = Counter(c["type"] for c in top["cells"].values() if c["type"] != LEAF)
    if any("ff" in t.lower() or "mem" in t or "latch" in t.lower() for t in logic):
        raise ValueError("extra state outside bank hierarchy")
    if target in ALLOWED and logic.keys() - ALLOWED[target]:
        raise ValueError("unexpected direct output cells")
    ports = top["ports"]
    links = dict(clk="clk", rst="rst", re="re", raddr="ra", waddr="wa", wdata="wdata", mask="mask")
    enables = set()
    if len(set(ports["lanes"]["bits"])) != 8*group.n:
        raise ValueError("aliased lane outputs")
    for i in range(group.n):
        pins = top["cells"][f"b{i}"]["connections"]
        for pin, ext in links.items():
            if pins[pin] != ports[ext]["bits"]:
                raise ValueError(f"b{i}.{pin}: unexpected source")
        if pins["q"] != ports["lanes"]["bits"][8*i:8*i+8]:
            raise ValueError(f"b{i}.q: missing or misplaced lane")
        enables.add(tuple(pins["we"]))
    if len(enables) != group.n:
        raise ValueError("bank write enables alias")
    if target == "gates":
        storage = dict(enabled_data_flops=24*group.n)
    else:
        storage = dict(memory_cells=group.n, reads=group.n, writes=group.n)
    return dict(parent_cells=logic, output_flops=8*group.n, **storage)


def replay(work, group, target, text, vector, expected):
    if target in ("v", "sv"):
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
        collect = "opt; memory_share; memory_collect; opt_clean; check -assert; write_json raw.json"
        original = f"dut.{target}"
    else:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
        collect = "write_json raw.json; write_verilog -noattr raw.v"
        original = "raw.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top Banks; check -assert; design -save source; "
        f"{collect}; design -load source; synth -top Banks -flatten -noabc; "
        "check -assert; scc -expect 0; select -assert-none t:$mem*; "
        "write_json mapped.json; write_verilog -noattr mapped.v", timeout=120)
    if target in ALLOWED:
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")
    raw = inspect(group, target, json.loads((work / "raw.json").read_text())["modules"])
    flat = module_for(group, json.loads((work / "mapped.json").read_text())["modules"])
    cells = {k: c for k, c in flat["cells"].items() if c["type"] != "$scopeinfo"}
    cost = mapped(dict(cells=cells))
    if cost["flops"] != group.n*32:
        raise ValueError(f"expected {group.n*32} bits after synthesis, got {cost}")
    replay_pair(work, group, vector, original, expected)
    return dict(raw=raw, mapped=dict(flops=cost["flops"], combinational=cost["cells"]-cost["flops"]))
