"""Read back the real wires, controls and storage of the 4x4 design."""
from collections import Counter

from ...stage7a.runner import check_hierarchy, check_ports
from ...stage8a.small import check_cells
from ..pe.oracle import INPUTS as PE_INPUTS, OUTPUTS as PE_OUTPUTS
from .oracle import INPUTS, OUTPUTS

TOP = "TinyTpu"
CONTROL = dict(clk=1, rst_n=1)
PORTS = {
    TOP: (INPUTS, OUTPUTS),
    "Array4": (dict(**CONTROL, load_weight=1, weight_col=32, act_west=32),
               dict(psum_south=128, dbg_weight=128, dbg_act=128, dbg_psum=512)),
    "Input4": (INPUTS, dict(a_buf=128, b_buf=128)),
    "Controller4": (dict(**CONTROL, start=1, a_buf=128, b_buf=128),
                    dict(load_weight=1, weight_col=32, act_west=32, stream_cyc=3,
                         drain_cyc=2, fsm_state=3, done=1)),
    "Result4": (dict(**CONTROL, fsm_state=3, stream_cyc=3, drain_cyc=2,
                     done=1, psum_south=128), dict(c_buf=512)),
    "Pe": (PE_INPUTS["Pe"], PE_OUTPUTS["Pe"]),
    "Mul8": (dict(a=8, b=8), dict(product=16)),
}
CHILDREN = {
    TOP: dict(inputs4="Input4", ctrl="Controller4", array4="Array4", results="Result4"),
    "Array4": {f"pe{r}{c}": "Pe" for r in range(4) for c in range(4)},
    "Pe": {"mul": "Mul8"}, "Controller4": {}, "Input4": {}, "Result4": {}, "Mul8": {},
}
WIDTHS = {"Input4": [128, 128], "Pe": [8, 8, 32], "Result4": [32]*16,
          "Array4": [4], "Controller4": [1, 2, 2, 3, 3]}


def check_array(module):
    """Trace each input to a boundary or a specific registered neighbour."""
    wires = {name: port["bits"] for name, port in module["ports"].items()}
    select = module["netnames"]["load_col_oh"]["bits"]
    enables = {}
    for cell in module["cells"].values():
        if cell["type"] in ("$and", "$_AND_"):
            p = cell["connections"]
            enables[frozenset((p["A"][0], p["B"][0]))] = p["Y"][:1]
    loads = [enables.get(frozenset([wires["load_weight"][0], bit])) for bit in select]
    if len(select) != 4 or None in loads or len({p[0] for p in loads}) != 4:
        raise ValueError("Array4: expected four distinct gated column strobes")

    def lane(signal, i, width):
        return wires[signal][i*width:(i+1)*width]

    for i in range(16):
        r, c = divmod(i, 4)
        name = f"pe{r}{c}"
        expected = dict(clk=wires["clk"], rst_n=wires["rst_n"], load_weight=loads[c],
                        weight_in=lane("weight_col", r, 8),
                        act_in=lane("dbg_act", i-1, 8) if c else lane("act_west", r, 8),
                        psum_in=lane("dbg_psum", i-4, 32) if r else ["0"]*32,
                        dbg_weight=lane("dbg_weight", i, 8),
                        act_out=lane("dbg_act", i, 8), psum_out=lane("dbg_psum", i, 32))
        pins = module["cells"][name]["connections"]
        for pin, bits in expected.items():
            if pins[pin] != bits:
                raise ValueError(f"Array4.{name}.{pin}: expected {bits}, got {pins[pin]}")
    if wires["psum_south"] != wires["dbg_psum"][-128:]:
        raise ValueError("Array4: south boundary is not the last row")
    taps = wires["dbg_weight"] + wires["dbg_act"] + wires["dbg_psum"]
    if len(set(taps)) != 16*48 or not all(type(b) is int for b in taps):
        raise ValueError("Array4: shorted or constant PE outputs")


def check_top(module, delayed=False):
    wires = {p: info["bits"] for p, info in module["ports"].items()}
    nodes = {name: module["cells"][name]["connections"] for name in CHILDREN[TOP]}
    for name, kind in CHILDREN[TOP].items():
        inputs = PORTS[kind][0]
        for pin in inputs:
            if pin in wires:
                expected = wires[pin]
            elif pin in ("a_buf", "b_buf"):
                expected = nodes["inputs4"][pin]
            elif pin == "psum_south":
                expected = nodes["array4"][pin]
            else:
                expected = nodes["ctrl"][pin]
            if nodes[name][pin] != expected:
                raise ValueError(f"{name}.{pin}: incorrect top wiring")
    for name, node, pin in (("done", "ctrl", "done"), ("c_buf", "results", "c_buf"),
                            ("dbg_fsm_state", "ctrl", "fsm_state"),
                            ("dbg_west", "ctrl", "act_west"), ("dbg_south", "array4", "psum_south"),
                            *((s, "array4", s) for s in ("dbg_act", "dbg_psum", "dbg_weight"))):
        if delayed and name == "c_buf":
            if (nodes[node][pin][:480] != wires[name][:480]
                    or module["netnames"]["prev"]["bits"] != wires[name][480:]):
                raise ValueError("TinyTpu.c_buf: incorrect delay injection")
        elif nodes[node][pin] != wires[name]:
            raise ValueError(f"TinyTpu.{name}: expected {node}.{pin}")


def register(cell, raw_target):
    p, kind = cell["connections"], cell["type"]
    if raw_target and raw_target != "gates" and kind == "$adff":
        params = cell["parameters"]
        if int(params["CLK_POLARITY"], 2) == 1 and int(params["ARST_POLARITY"], 2) == 0:
            return p["CLK"], p["ARST"], int(params["ARST_VALUE"], 2)
    allowed = {"$_DFF_PN0_": 0, "$_DFF_PN1_": 1}
    if raw_target is None:
        allowed.update({"$_DFFE_PN0P_": 0, "$_DFFE_PN1P_": 1})
    if raw_target in ("gates", None) and kind in allowed and len(p["Q"]) == 1:
        return p["C"], p["R"], allowed[kind]
    raise ValueError(f"unexpected register type or polarity: {kind}")


STATE_ORDER = {
    "Pe": ["activation", "result", "weight"],
    "Input4": ["a_store", "b_store"],
    "Result4": [f"c{r}{c}" for r in range(4) for c in range(4)],
}


def check_state(name, module, raw_target, mutation=None):
    mapped = raw_target is None
    ports = module["ports"]
    bits, widths, logic = {}, [], []
    for cell in module["cells"].values():
        pins, kind = cell["connections"], cell["type"]
        if kind in CHILDREN:
            continue
        if raw_target == "gates" and any(len(v) != 1 for v in pins.values()):
            raise ValueError(f"{name}: multi-bit gate")
        if "Q" not in pins:
            # proc runs opt_expr: a word-level equality to zero can become $logic_not.
            if raw_target == "rtlil" and kind == "$logic_not" and len(pins["Y"]) == 1:
                continue
            logic.append(kind)
            continue
        clk, reset, value = register(cell, raw_target)
        if clk != ports["clk"]["bits"] or reset != ports["rst_n"]["bits"]:
            raise ValueError(f"{name}: register uses wrong clock or reset")
        widths.append(len(pins["Q"]))
        for i, bit in enumerate(pins["Q"]):
            if type(bit) is not int or bit in bits:
                raise ValueError(f"{name}: invalid or shared state")
            bits[bit] = (value >> i) & 1
    if raw_target in ("gates", "rtlil"):
        check_cells(raw_target, logic)
    expected = [32] if mutation == "late_last" and name == TOP else WIDTHS.get(name, [])
    if raw_target and raw_target != "gates" and sorted(widths) != expected:
        raise ValueError(f"{name}: unexpected register widths {widths}")
    count = sum(expected)
    if name == "Controller4" and mapped and ports["fsm_state"]["bits"][2] == "0":
        count -= 1  # Only state codes 0..3 are reachable.
    masked = name == "Input4" and mapped and mutation == "bad_sign"
    if masked:
        count -= 1  # The injected sign bit is tied low. All 255 other bits must remain.
    if len(bits) != count:
        raise ValueError(f"{name}: {len(bits)} register bits, expected {count}")
    if name == "Array4":
        col = module["netnames"]["load_col_oh"]["bits"]
        if [bits.get(b) for b in col] != [1, 0, 0, 0]:
            raise ValueError("Array4: reset must select column zero")
    elif any(bits.values()):
        raise ValueError(f"{name}: expected reset to zero")
    if name in STATE_ORDER:
        outputs = [b for pin in PORTS[name][1] for b in ports[pin]["bits"]]
        order = [b for reg in STATE_ORDER[name] for b in module["netnames"][reg]["bits"]]
        if outputs != order:
            raise ValueError(f"{name}: register bit order changed")
        if masked and outputs.pop(7) != "0":
            raise ValueError("Input4: expected only a_buf[7] tied low")
        if set(outputs) != bits.keys():
            raise ValueError(f"{name}: outputs must be independent registers")
    return count


def structure(top, modules, raw_target, _fault, *, mutation=None):
    copies = Counter()

    def visit(name):
        copies[name] += 1
        for child in CHILDREN[name].values():
            visit(child)

    visit(top)
    check_hierarchy(modules, {k: CHILDREN[k] for k in copies}, netlist=True)
    states = {}
    total = 0
    for name, module in modules.items():
        check_ports(module, *PORTS[name])
        total += copies[name] * (len(module["cells"]) - len(CHILDREN[name]))
        states[name] = check_state(name, module, raw_target, mutation) * copies[name]
    if "Array4" in modules:
        check_array(modules["Array4"])
    if top == TOP:
        check_top(modules[TOP], mutation == "late_last")
    return dict(state_bits=sum(states.values()), by_module=states, primitive_cells=total)
