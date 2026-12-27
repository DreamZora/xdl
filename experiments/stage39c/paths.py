"""Pin connectivity through consecutive mapped data registers, excluding control arcs."""
from collections import Counter
from functools import cache
from itertools import product

from . import require


def support(cell):
    """Return the input nets that can affect this LUT or carry with its actual ties."""
    pins = cell["connections"]
    carry = cell["type"] == "SB_CARRY"
    names = ("I0", "I1", "CI") if carry else ("I0", "I1", "I2", "I3")
    bits = [pins[p][0] for p in names]
    signals = sorted({b for b in bits if type(b) is int})
    require(all(type(b) is int or b in ("0", "1") for b in bits), "unknown tied LUT input")
    table = {}
    for values in product((0, 1), repeat=len(signals)):
        assigns = dict(zip(signals, values))
        args = [assigns[b] if type(b) is int else int(b) for b in bits]
        if carry:
            result = int(sum(args) >= 2)
        else:
            index = sum(bit << i for i, bit in enumerate(args))
            result = int(cell["parameters"]["LUT_INIT"][-index-1])
        table[values] = result
    return [b for i, b in enumerate(signals)
            if any(value != table[key[:i]+(1-key[i],)+key[i+1:]] for key, value in table.items())]


def paths(module, design, old):
    """Follow D pins only. A hard RAM output is a separate source in the sink cone."""
    cells = module["cells"].values()
    counts = Counter(c["type"] for c in cells if c["type"] != "$scopeinfo")
    clk = module["ports"]["clk"]["bits"]
    combinational, data, ram = {}, {}, set()
    for cell in cells:
        kind, pins = cell["type"], cell["connections"]
        if kind in ("SB_LUT4", "SB_CARRY"):
            bit, = pins["O" if kind == "SB_LUT4" else "CO"]
            combinational[bit] = support(cell)
        elif kind.startswith("SB_DFF"):
            require(pins["C"] == clk, "wrong FF clock")
            data[pins["Q"][0]] = pins["D"][0]
        elif kind == "SB_RAM40_4K":
            require(pins["RCLK"] == pins["WCLK"] == clk, "wrong RAM clock")
            ram.update(pins["RDATA"])
        else:
            require(kind == "$scopeinfo", "unknown cell "+kind)

    @cache
    def cone(bit):
        # Length in combinational cells. Keep the longest route per start net.
        if bit not in combinational:
            return {bit: 0}
        found = {}
        for source in combinational[bit]:
            for origin, n in cone(source).items():
                found[origin] = max(found.get(origin, 0), n+1)
        return found

    source = module["ports"][design.data]["bits"]
    target = module["ports"][design.sink]["bits"]
    require(len(target) == len(source) == design.inputs[design.data], "wrong consumer width")
    lanes, from_memory = {}, []
    for i, bit in enumerate(target):
        require(bit in data, "missing consumer register")
        sources = cone(data[bit])
        if ram.intersection(sources):
            from_memory.append(i)
        route = [depth for q, depth in sources.items() if q in data and source[i] in cone(data[q])]
        if route:
            lanes[str(i)] = max(route)
    if not old:
        require(len(lanes) == len(target), f"missing same-bit forwarding route: {lanes}")
    return dict(cells=dict(counts), flops=len(data), forwarded=lanes, from_ram=from_memory)
