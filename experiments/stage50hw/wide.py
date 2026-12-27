"""Packed two-state replay of large, purely combinational gate graphs."""
from graphlib import TopologicalSorter
import json

from ..baselines.runner import replay_hw
from ..rtl_map.audit import require
from ..stage7a.runner import check_hierarchy, check_ports
from ..stage8a.small import check_cells
from ..stage8a.tracking import DIRECT
from ..stage13.hardware import logic
from ..syntax.verify_rtl import run, write_dut, yosys_read


def wide(case):
    return case.name == "Products" and case.params["A"] * case.params["B"] >= 512


def packed(module, case):
    """Bit i in every integer lane is the value of that wire on sample i."""
    require(not case.state_bits, "expected combinational logic")
    check_ports(module, case.inputs, case.outputs)
    mask = (1 << len(case.vectors)) - 1
    values = {"0": 0, "1": mask}
    gates, order = {}, TopologicalSorter()
    for name, port in module["ports"].items():
        if port["direction"] == "input":
            for j, bit in enumerate(port["bits"]):
                require(bit not in values, "overlapping input pins")
                values[bit] = sum(((p[name] >> j) & 1) << i for i, (p, _) in enumerate(case.vectors))
    for cell in module["cells"].values():
        kind = cell["type"]
        if kind == "$scopeinfo":
            continue
        pins = {}
        for name, bits in cell["connections"].items():
            pins[name], = bits
        output = pins.pop("Y")
        require(output not in values and output not in gates, "overlapping drivers")
        order.add(output, *pins.values())
        gates[output] = kind, pins
    for wire in order.static_order():
        if wire in values:
            continue
        require(wire in gates, f"unresolved input {wire}")
        kind, pins = gates[wire]
        get = lambda name: values[pins[name]]
        if kind == "$_AND_":
            value = get("A") & get("B")
        elif kind == "$_OR_":
            value = get("A") | get("B")
        elif kind == "$_XOR_":
            value = get("A") ^ get("B")
        elif kind == "$_NOT_":
            value = mask ^ get("A")
        elif kind == "$_MUX_":
            value = (get("A") & ~get("S")) | (get("B") & get("S"))
        else:
            raise ValueError(f"unexpected cell {kind}")
        values[wire] = value
    for name in case.outputs:
        lanes = [values[bit] for bit in module["ports"][name]["bits"]]
        for i, (_, expected) in enumerate(case.vectors):
            actual = sum(((lane >> i) & 1) << j for j, lane in enumerate(lanes))
            require(actual == expected[name], f"{case.key} sample {i+1} {name}={actual}, expected {expected[name]}")


def hardware(work, case, graph, fmt, source):
    if fmt in DIRECT:
        (work/"dut.il").write_text(source)
        read = "read_rtlil dut.il"
    else:
        write_dut(work, source, fmt)
        read = yosys_read(fmt)+"; proc"
    setup = f"{read}; hierarchy -check -top Products; check -assert; "
    # Keep the 46h synthesis pass sequence, including its observation passes.
    # Flattening the direct gate input for evaluation runs in a separate process.
    run(work, "yosys", "-q", "-p", setup+
        "write_json raw.json; write_verilog -noattr raw.v; "
        "synth -top Products -flatten -noabc; check -assert; scc -expect 0; "
        "write_json mapped.json; write_verilog -noattr mapped.v", timeout=120)
    raw = json.loads((work/"raw.json").read_bytes())["modules"]
    check_hierarchy(raw, graph, netlist=True)
    check_ports(raw["Products"], case.inputs, case.outputs)
    if fmt == "gates":
        run(work, "yosys", "-q", "-p", setup+"flatten; write_json flat.json", timeout=120)
        flat = json.loads((work/"flat.json").read_bytes())["modules"]["Products"]
        check_cells(fmt, [c["type"] for c in flat["cells"].values() if c["type"] != "$scopeinfo"])
        packed(flat, case)
    else:
        if fmt == "rtlil":
            write_dut(work, (work/"raw.v").read_text(), "v")
        replay_hw(work, case, "v" if fmt in DIRECT else fmt, None)
    mapped = json.loads((work/"mapped.json").read_bytes())["modules"]["Products"]
    packed(mapped, case)
    return logic(mapped)
