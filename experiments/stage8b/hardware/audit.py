"""Check storage structures independently of both Xumi frontends."""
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


def image_words(case, initial):
    if len(initial) != case.depth or any(not 0 <= n < 1 << case.width for n in initial):
        raise ValueError("wrong image size or word width")
    return [f"{n:0{case.width}b}" for n in initial]


def shape(case, module, initial=None):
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
    init = ("x" * (case.width * case.depth) if initial is None
            else "".join(reversed(image_words(case, initial))))
    if p["INIT"] != init:
        raise ValueError("wrong memory initialization or word order")
    pins = bank["connections"]
    if pins["WR_CLK"] != module["ports"]["clk"]["bits"]:
        raise ValueError("write clock must be clk")
    for pin in ("WR_DATA", "WR_EN", "RD_DATA"):
        if len(pins[pin]) != case.width:
            raise ValueError(f"wrong width on {pin}")
    return int(p["RD_CLK_ENABLE"], 2)


def flops(cells):
    return sum(len(cell["connections"]["Q"]) for cell in cells if "DFF" in cell["type"].upper())


def gate_image(case, module, initial):
    names = module["netnames"]
    actual = {n: net["attributes"]["init"] for n, net in names.items() if "init" in net["attributes"]}
    if initial is None:
        if actual:
            raise ValueError("unexpected initialization in gate-level design")
        return
    expected = {f"xumi$cells${i}": bits for i, bits in enumerate(image_words(case, initial))}
    if actual != expected:
        raise ValueError("wrong gate initialization or word order")
    pins = [bit for n in actual for bit in names[n]["bits"]]
    states = [c["connections"]["Q"][0] for c in module["cells"].values() if c["type"] == "$_DFFE_PP_"]
    if len(set(pins)) != len(states) or Counter(pins) != Counter(states):
        raise ValueError("initialization does not cover the storage flops")


def direct(case, target, module, initial=None, *, forwarding=False):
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
        gate_image(case, module, initial)
        storage = 0  # all memory bits are already counted as flip-flops
    else:
        extra = {"$mem_v2"}
        if shape(case, module, initial):
            raise ValueError("word-level read registers must be external to the memory")
        storage = case.width * case.depth
    unexpected = kinds.keys() - ALLOWED[target] - extra
    if unexpected:
        raise ValueError(f"unexpected {target} cells {sorted(unexpected)}")
    state = flops(cells) + storage
    expected = state_bits(case)
    if forwarding:
        if target != "rtlil" or case.mode not in ("read_old", "read_new"):
            raise ValueError("forwarding requires a synchronous word-level read")
        expected += 3*case.width+2
        drivers = [cell for cell in cells if cell["type"] == "$sdff"]
        if len(drivers) != 6 or any(c["connections"]["CLK"] != module["ports"]["clk"]["bits"]
                                    for c in drivers):
            raise ValueError("expected six synchronous forwarding registers on clk")
        seen = set()
        for role in ("old", "same", "data", "lanes", "previous", "re"):
            name = f"xumi$cells$ram${role}_q"
            pins = module["netnames"].get(name, {}).get("bits", [])
            if (len(pins) != (1 if role in ("same", "re") else case.width)
                    or len(set(pins)) != len(pins) or seen.intersection(pins)
                    or sum(c["connections"]["Q"] == pins for c in drivers) != 1):
                raise ValueError(f"wrong register for {role}")
            seen.update(pins)
    if state != expected:
        raise ValueError(f"expected {expected} bits before synthesis, got {state}")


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
