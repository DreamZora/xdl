"""Check both RTL dialects and both direct netlists, before and after synthesis."""
from ...stage7a.runner import check_hierarchy, check_ports
from ...stage8a.small import check_cells
from .oracle import INPUTS, OUTPUTS

PAIRS = {"PeRow": ("left", "right"), "PeColumn": ("upper", "lower")}


def check_pair(top, module, fault):
    # Neither the row nor the column feeds both registered outputs to its neighbour.
    for index, instance in enumerate(PAIRS[top]):
        pins = module["cells"][instance]["connections"]
        expected = dict(clk="clk", rst_n="rst_n")
        if not fault:
            expected.update({p: p + str(index) for p in OUTPUTS["Pe"]})
            if top == "PeRow":
                expected.update(load_weight=f"load{index}", weight_in="weight_in",
                                act_in="act_out0" if index else "act_in", psum_in=f"psum{index}")
            else:
                expected.update(load_weight="load_weight", weight_in=f"weight{index}",
                                act_in=f"act{index}", psum_in="psum_out0" if index else "psum_in")
        for pin, actual in expected.items():
            if pins[pin] != module["ports"][actual]["bits"]:
                raise ValueError(f"{top}.{instance}.{pin} must connect to {actual}")


def structure(top, modules, raw_target=None, fault=None):
    graph = {"Pe": {"mul": "Mul8"}, "Mul8": {}}
    if top in PAIRS:
        graph[top] = dict.fromkeys(PAIRS[top], "Pe")
    check_hierarchy(modules, graph, netlist=True)
    check_ports(modules["Pe"], INPUTS["Pe"], OUTPUTS["Pe"])
    if top in PAIRS:
        check_ports(modules[top], INPUTS[top], OUTPUTS[top])
        check_pair(top, modules[top], fault)
    state, logic, widths = [], [], []
    ports = modules["Pe"]["ports"]
    for name, module in modules.items():
        for cell in module["cells"].values():
            kind = cell["type"]
            if kind in modules:
                continue
            pins = cell["connections"]
            if raw_target == "gates" and any(len(bits) != 1 for bits in pins.values()):
                raise ValueError(f"{name}: multi-bit gate pin")
            if "Q" not in pins:
                logic.append(kind)
                continue
            if ((raw_target == "rtlil" and kind != "$adff")
                    or (raw_target == "gates" and kind != "$_DFF_PN0_")):
                raise ValueError(f"{name}: wrong register type {kind} for {raw_target}")
            widths.append(len(pins["Q"]))
            if kind == "$adff":
                params = cell["parameters"]
                valid = (int(params["CLK_POLARITY"], 2), int(params["ARST_POLARITY"], 2),
                         int(params["ARST_VALUE"], 2)) == (1, 0, 0)
                clk, rst = "CLK", "ARST"
            else:
                valid = kind in ("$_DFF_PN0_", "$_DFFE_PN0P_")
                clk, rst = "C", "R"
            if (name != "Pe" or not valid or pins[clk] != ports["clk"]["bits"]
                    or pins[rst] != ports["rst_n"]["bits"]):
                raise ValueError(f"{name}: unexpected register or clock/reset wiring {cell}")
            state.extend(pins["Q"])
    expected = [bit for p in OUTPUTS["Pe"] for bit in ports[p]["bits"]]
    if len(set(state)) != 48 or sorted(state) != sorted(expected):
        raise ValueError("Pe: expected 48 independent state bits driving the three outputs")
    if raw_target == "rtlil" and sorted(widths) != [8, 8, 32]:
        raise ValueError("Pe: expected three word-level registers")
    if raw_target in ("rtlil", "gates"):
        check_cells(raw_target, logic)
    # Expand both calls, excluding the instance wrappers from primitive counts.
    copies = 1 if top == "Pe" else 2
    cells = sum((len(m["cells"]) - len(graph[name])) * (1 if name == top else copies)
                for name, m in modules.items())
    return dict(state_bits=copies * len(state), primitive_cells=cells)
