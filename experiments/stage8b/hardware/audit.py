"""Check storage structures independently of both XDL frontends."""
from collections import Counter

from ...stage7a.runner import check_ports
from ...stage8a.small import ALLOWED


def state_bits(case):
    """Count source bits, including the full-width head and tail even at D=1."""
    if case.mode == "fifo":
        control = case.depth.bit_length() + 2 * max(1, (case.depth - 1).bit_length())
    else:
        control = 0 if case.mode == "read_now" else case.width
    return case.depth * case.width + control


def module_for(case, modules):
    if set(modules) != {case.top}:
        raise ValueError(f"expected just {case.top}, got {list(modules)}")
    module = modules[case.top]
    inputs, outputs = case.ports
    check_ports(module, dict(clk=1, **inputs), outputs)
    if module.get("memories"):
        raise ValueError("uncollected storage outside the cell inventory")
    return module


def shape(case, module):
    """Inspect the actual memory cell, including the clock and unused initial bits."""
    banks = [cell for cell in module["cells"].values() if cell["type"].startswith("$mem")]
    if len(banks) != 1 or banks[0]["type"] != "$mem_v2":
        raise ValueError(f"expected one $mem_v2, got {[c['type'] for c in banks]}")
    bank, = banks
    p = bank["parameters"]
    expected = dict(SIZE=case.depth, WIDTH=case.width, OFFSET=0, RD_PORTS=1, WR_PORTS=1,
                    WR_CLK_ENABLE=1, WR_CLK_POLARITY=1)
    actual = {key: int(p[key], 2) for key in expected}
    if actual != expected:
        raise ValueError(f"expected 1R1W {expected}, got {actual}")
    if p["INIT"] != "x" * (case.width * case.depth):
        raise ValueError("uninitialized storage contains known bits")
    pins = bank["connections"]
    if pins["WR_CLK"] != module["ports"]["clk"]["bits"]:
        raise ValueError("write clock must be clk")
    for pin in ("WR_DATA", "WR_EN", "RD_DATA"):
        if len(pins[pin]) != case.width:
            raise ValueError(f"wrong width on {pin}")
    return int(p["RD_CLK_ENABLE"], 2)


def flops(cells):
    return sum(len(cell["connections"]["Q"]) for cell in cells if "DFF" in cell["type"].upper())


def direct(case, target, module):
    cells = module["cells"].values()
    kinds = Counter(cell["type"] for cell in cells)
    if target == "gates":
        extra = {"$_DFFE_PP_"}
        if any(len(bits) != 1 for cell in cells for bits in cell["connections"].values()):
            raise ValueError("multi-bit gate pin")
        if kinds["$_DFFE_PP_"] != case.width * case.depth:
            raise ValueError(f"expected {case.width * case.depth} bits of enabled storage")
        for cell in cells:
            if "DFF" in cell["type"] and cell["connections"]["C"] != module["ports"]["clk"]["bits"]:
                raise ValueError("wrong clock for gate-level state")
        if any("init" in net["attributes"] for net in module["netnames"].values()):
            raise ValueError("unexpected initialization in gate-level design")
        storage = 0  # all memory bits are already counted as flip-flops
    else:
        extra = {"$mem_v2"}
        if shape(case, module):
            raise ValueError("word-level read registers must be external to the memory")
        storage = case.width * case.depth
    unexpected = kinds.keys() - ALLOWED[target] - extra
    if unexpected:
        raise ValueError(f"unexpected {target} cells {sorted(unexpected)}")
    state = flops(cells) + storage
    if state != state_bits(case):
        raise ValueError(f"expected {state_bits(case)} bits before synthesis, got {state}")


def mapped(module):
    cells = module["cells"].values()
    for cell in cells:
        name = cell["type"]
        if not name.startswith("$_") or "LATCH" in name:
            raise ValueError(f"unexpected synthesized cell {name}")
        if any(len(bits) != 1 for bits in cell["connections"].values()):
            raise ValueError("synthesized gate has a multi-bit pin")
    n = flops(cells)
    if not n:
        raise ValueError("synthesis removed all state")
    return dict(cells=len(cells), flops=n)
