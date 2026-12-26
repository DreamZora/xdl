"""Independent clock-cell, synchronizer and port checks on Yosys JSON."""
from ..stage7a.runner import check_ports

# One entry per physical bit. Codes encode the clock/gate polarity, then
# reset polarity and reset value. A release chain uses two negative-edge
# asynchronously-set flops. Its output drives positive asynchronous resets.
EDGE = {
    "rising": ["SDFF_PN0"],
    "falling": ["SDFF_NN0"],
    "high": ["DLATCH_P"],
    "low": ["DLATCH_N"],
    "phases": ["DFF_P", "DFF_N"],
    "async_high": ["DFF_PP1"],
    "async_low": ["DFF_NN0"],
    "pin": ["DFF_P", "DFF_P"],
    "shared": ["DFF_PP1", "DFF_PP1", "DFF_NP1", "DFF_NP1", "DFF_PP0", "DFF_NP0", "DFF_NP0"],
    "level": ["SDFF_PP0", "DFF_NN1", "DFF_NN1", "DFF_NP0", "DFF_NP0"],
}
EDGE["level_reversed"] = EDGE["level"]


def _word(cell):
    params = cell["parameters"]

    def polarity(name):
        return {0: "N", 1: "P"}[int(params[name + "_POLARITY"], 2)]

    width = len(cell["connections"]["Q"])
    if cell["type"] == "$dlatch":
        return ["DLATCH_" + polarity("EN")] * width
    clk = polarity("CLK")
    if cell["type"] == "$dff":
        return ["DFF_" + clk] * width
    kind, reset = {"$adff": ("DFF_", "ARST"), "$sdff": ("SDFF_", "SRST")}[cell["type"]]
    initial = int(params[reset + "_VALUE"], 2)
    return [kind + clk + polarity(reset) + str(initial >> i & 1) for i in range(width)]


def _states(module, target):
    """Index physical state bits by Q even if one word cell spans two stages."""
    states = {}
    for cell in module["cells"].values():
        pins = cell["connections"]
        kind = cell["type"]
        if "Q" not in pins:
            if kind not in {"rtlil": ("$mux", "$not"), "gates": ("$_MUX_", "$_NOT_")}[target]:
                raise ValueError(f"{target}: unexpected cell {kind}")
            continue
        if target == "gates":
            if not kind.startswith("$_") or not kind.endswith("_") or any(len(v) != 1 for v in pins.values()):
                raise ValueError(f"expected one-bit state cell, got {kind}")
            codes = [kind[2:-1]]
        else:
            codes = _word(cell)
        clock = next(pins[k][0] for k in ("CLK", "C", "E", "EN") if k in pins)
        reset = next((pins[k][0] for k in ("ARST", "SRST", "R") if k in pins), None)
        for q, d, code in zip(pins["Q"], pins["D"], codes, strict=True):
            if q in states:
                raise ValueError("duplicate Q bit")
            states[q] = (code, clock, reset, d)
    return states


def _bridge(module, states):
    def port(name):
        return module["ports"][name]["bits"][0]

    def release(signal, code, clk, rst):
        first = states[signal][3]
        return {first: (code, clk, rst, "0"), signal: (code, clk, rst, first)}

    if "rst" in module["ports"]:
        held, seen = port("held"), port("y")
        src = dst = port("clk")
        src_reset = states[held][2]
        dst_reset = states[seen][2]
        expected = {held: ("DFF_PP0", src, src_reset, port("a"))}
        expected.update(release(src_reset, "DFF_PP1", src, port("rst")))
        expected.update(release(dst_reset, "DFF_NP1", dst, port("rst")))
    else:
        held, seen = port("held_out"), port("seen_out")
        dst = port("clk_dst")
        dst_reset = states[seen][2]
        expected = {held: ("SDFF_PP0", port("clk_src"), port("rst_src"), port("data_in"))}
        expected.update(release(dst_reset, "DFF_NN1", dst, port("rst_dst_n")))
    meta = states[seen][3]
    expected[meta] = ("DFF_NP0", dst, dst_reset, held)
    expected[seen] = ("DFF_NP0", dst, dst_reset, meta)
    if states != expected:
        raise ValueError(f"wrong release or level chain: {states} expected {expected}")
    return set(states) - {held}


def _synchronizers(module, states, name):
    if name == "pin":
        ports = module["ports"]
        clk, data, out = (ports[k]["bits"][0] for k in ("clk", "a", "y"))
        meta = states[out][3]
        if states != {meta: ("DFF_P", clk, None, data), out: ("DFF_P", clk, None, meta)}:
            raise ValueError(f"bad reset-free chain {states}")
        expected = {meta, out}
    else:
        expected = _bridge(module, states)
    marked = {bit for net in module["netnames"].values()
              if net["attributes"].get("ASYNC_REG") == "TRUE" for bit in net["bits"]}
    if marked != expected:
        raise ValueError(f"ASYNC_REG must mark release and sampling bits {expected}, got {marked}")


def check_clock(case, modules, target, *, mapped=False):
    if set(modules) != {case.top}:
        raise ValueError(f"{case.name}: wrong modules {sorted(modules)}")
    module = modules[case.top]
    check_ports(module, dict.fromkeys(case.inputs, 1), dict.fromkeys(case.outputs, 1))
    count = sum(len(c["connections"].get("Q", ())) for c in module["cells"].values())
    if count != len(EDGE[case.name]):
        raise ValueError(f"{case.name}: wrong state count {count}")
    # Synthesis may absorb an enable mux into a DFFE. The synchronizers
    # must retain their full state and original controls after mapping.
    bridge = case.name in ("level", "level_reversed", "pin", "shared")
    if not mapped or bridge:
        states = _states(module, "gates" if mapped else target)
        if sorted(s[0] for s in states.values()) != sorted(EDGE[case.name]):
            raise ValueError(f"{case.name}: unexpected polarity or reset type {states}")
        if bridge:
            _synchronizers(module, states, case.name)
    return count
