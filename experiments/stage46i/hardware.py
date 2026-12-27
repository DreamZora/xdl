"""Check inferred physical port counts after coalescing per-bit RTL writes."""
import json
from types import SimpleNamespace

from ..rtl_map.audit import require
from ..stage7a.runner import check_hierarchy, check_ports
from ..stage8b.hardware.audit import flops, gate_image, shape
from ..stage8b.hardware.runner import replay
from ..stage8c.hardware import FILES
from ..stage13.hardware import logic
from ..syntax.verify_rtl import check_language, run, yosys_read
from .project import graph


def inventory(c, library, raw, fmt):
    check_hierarchy(raw, graph(c, library), netlist=True)
    check_ports(raw[c.name], dict(clk=1, **c.ports[0]), c.ports[1])
    banks = []
    registers = 0
    lanes = 0
    for name, module in raw.items():
        require(not module.get("memories"), "uncollected memories")
        cells = module["cells"].values()
        registers += flops(cells)
        for cell in cells:
            pins = cell["connections"]
            if "DFF" in cell["type"].upper():
                clk = pins["C"] if fmt == "gates" else pins["CLK"]
                require(clk == module["ports"]["clk"]["bits"], "local clock mismatch")
                lanes += int(cell["type"] == "$_DFFE_PP_")
            if cell["type"] in raw and "clk" in pins:
                for control in ("clk", "rst"):
                    require(pins[control] == module["ports"][control]["bits"], "child controls")
            if cell["type"].startswith("$mem"):
                depth = int(cell["parameters"]["SIZE"], 2)
                # Isolate each actual bank for the existing 8b geometry audit.
                bank = SimpleNamespace(depth=depth, width=c.width)
                require(shape(bank, dict(cells={"bank": cell}, ports=module["ports"])) == 0,
                        "read register expected outside array")
                require(len(set(pins["WR_EN"])) == c.width, "mask bits tied together")
                banks.append(dict(depth=depth, width=c.width, reads=1, writes=1, enables=c.width))
        if fmt == "gates":
            gate_image(c, module, None)
    expected = 2*c.width+2
    if fmt == "gates":
        require(not banks and lanes == c.depth*c.width, "expanded storage mismatch")
        expected += lanes
    else:
        require(sorted(b["depth"] for b in banks) == sorted((c.low, c.high)), "missing or extra bank")
    require(registers == expected, f"{fmt} has {registers} registers, expected {expected}")
    return dict(banks=sorted(banks, key=lambda b: b["depth"]), storage_flops=lanes,
                read_and_selector_bits=registers-lanes)


def verify(work, c, rows, library, fault=None):
    results = {}
    for fmt, filename in FILES.items():
        if fmt in ("v", "sv"):
            check_language(work, fmt)
            read = yosys_read(fmt)+"; proc"
            inspect = "opt; memory_share; memory_collect; opt_clean"
            original = filename
        else:
            read = "read_rtlil "+filename
            inspect = "write_verilog -noattr raw.v"
            original = "raw.v"
        script = (f"{read}; hierarchy -check -top {c.top}; check -assert; design -save start; "
                  f"{inspect}; check -assert; write_json raw.json; design -load start; "
                  f"synth -flatten -noabc -top {c.top}; check -assert; scc -expect 0; "
                  "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v")
        run(work, "yosys", "-q", "-p", script, timeout=120)
        if original == "raw.v":
            check_language(work, "v", "raw")
        check_language(work, "v", "mapped")
        replay(work, c, rows, original, fault)
        if fault:
            results[fmt] = dict(raw=list(fault), mapped=list(fault))
            continue
        raw = json.loads((work/"raw.json").read_text())["modules"]
        mapped = json.loads((work/"mapped.json").read_text())["modules"]
        require(set(mapped) == {c.top}, "hierarchy not flattened")
        check_ports(mapped[c.top], dict(clk=1, **c.ports[0]), c.ports[1])
        results[fmt] = dict(raw=inventory(c, library, raw, fmt), mapped=logic(mapped[c.top]))
    return results
