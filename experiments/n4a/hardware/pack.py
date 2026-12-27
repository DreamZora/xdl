"""Reduce Icarus elaboration work by packing parallel one-bit Yosys cells.

Only equal-kind lanes sharing every scalar control are packed. Require
simplemap to recover every primitive, connection, output and initial bit
before replaying Yosys' Verilog writer output. No Python HDL simulation.
"""
from collections import defaultdict
from functools import cache
import json
import re

from ...stage7d.measure import digest
from ...syntax.verify_rtl import run

CONTROL = {"C": "CLK", "E": "EN", "R": "SRST", "S": "S"}
BASIC = {"$_NOT_": "$not", "$_AND_": "$and", "$_OR_": "$or", "$_XOR_": "$xor", "$_MUX_": "$mux"}


def initial(unit):
    values = {}
    for wire in unit["netnames"].values():
        if "init" in wire["attributes"]:
            bits = wire["bits"]
            init = wire["attributes"]["init"]
            for net, value in zip(bits, reversed(init), strict=True):
                if value == "x":
                    continue
                if type(net) is not int or value not in "01" or values.setdefault(net, value) != value:
                    raise ValueError("inconsistent data initialization")
    return values


def primitives(unit, names=None):
    def canonical(bit):
        return names[bit] if type(bit) is int and names is not None else bit

    cells = {}
    for cell in unit["cells"].values():
        if cell["type"] == "$scopeinfo":
            continue
        pins = {}
        for pin, bits in cell["connections"].items():
            bit, = bits
            pins[pin] = canonical(bit)
        output = pins.pop("Y" if "Y" in pins else "Q")
        if type(output) is not int or output in cells:
            raise ValueError("expected a unique output per primitive")
        cells[output] = cell["type"], pins
    return cells


def describe(kind, size):
    if kind in BASIC:
        params = {"WIDTH": size}
        if kind != "$_MUX_":
            params = dict(A_WIDTH=size, A_SIGNED=0, Y_WIDTH=size)
            if kind != "$_NOT_":
                params.update(B_WIDTH=size, B_SIGNED=0)
        return BASIC[kind], params
    match = re.fullmatch(r"\$_(S?DFF)(E?)_P(P[01])?([PN]?)_", kind)
    if not match:
        raise ValueError(f"unsupported gate {kind}")
    base, en, rst, polarity = match.groups()
    if bool(en) != bool(polarity) or base.startswith("S") != bool(rst):
        raise ValueError(f"unsupported controls {kind}")
    params = dict(WIDTH=size, CLK_POLARITY="1")
    if rst:
        params.update(SRST_POLARITY="1", SRST_VALUE=rst[1]*size)
    if en:
        params.update(EN_POLARITY=str(int(polarity == "P")))
    return "$"+(base+en).lower(), params


def pack(unit):
    prim = primitives(unit)
    init = initial(unit)

    @cache
    def level(bit):
        if bit not in prim or "DFF" in prim[bit][0]:
            return 0
        return 1+max(level(b) for b in prim[bit][1].values())

    groups = defaultdict(list)
    for bit, (kind, pins) in prim.items():
        ctrl = tuple(sorted((k, v) for k, v in pins.items() if k in CONTROL))
        groups[kind, ctrl, level(bit)].append(bit)
    cells, names = {}, {}
    for (kind, ctrl, _), bits in groups.items():
        bits.sort()
        for start in range(0, len(bits), 256):
            outputs = bits[start:start+256]
            width = len(outputs)
            tag = f"g{len(cells)}"
            cell, params = describe(kind, width)
            conns = {CONTROL[p]: [b] for p, b in ctrl}
            for p in prim[outputs[0]][1]:
                if p not in CONTROL:
                    conns[p] = [prim[b][1][p] for b in outputs]
            conns["Q" if "DFF" in kind else "Y"] = outputs
            cells["u"+tag] = dict(type=cell, hide_name=0, attributes={}, connections=conns,
                                  parameters={k: f"{v:032b}" if type(v) is int else v for k, v in params.items()})
            attrs = {}
            if any(b in init for b in outputs):
                attrs["init"] = "".join(init.get(b, "x") for b in reversed(outputs))
            names[tag] = dict(hide_name=0, bits=outputs, attributes=attrs)
    return dict(ports=unit["ports"], cells=cells, netnames=names, attributes={})


def verify(unit, grouped, restored):
    names = {}
    def identify(old, new):
        for expected, bit in zip(old, new, strict=True):
            if type(bit) is int:
                if type(expected) is not int or names.setdefault(bit, expected) != expected:
                    raise ValueError("unexpected net alias")
            elif expected != bit:
                raise ValueError("changed constant")
    if unit["ports"].keys() != restored["ports"].keys():
        raise ValueError("port inventory changed")
    for name, p in unit["ports"].items():
        actual = restored["ports"][name]
        if actual["direction"] != p["direction"]:
            raise ValueError(f"{name}: direction changed")
        identify(p["bits"], actual["bits"])
    for name, net in grouped["netnames"].items():
        identify(net["bits"], restored["netnames"][name]["bits"])
    if len(names) != len(set(names.values())):
        raise ValueError("split net")
    if initial(unit) != {names[k]: v for k, v in initial(restored).items()}:
        raise ValueError("initial contents changed")
    old = primitives(unit)
    if old != primitives(restored, names):
        raise ValueError("one-bit cells or pin bindings changed")
    return dict(primitives=len(old), groups=len(grouped["cells"]), initialized_bits=len(initial(unit)))


def compact(folder, top, source):
    unit = json.loads(source.read_bytes())["modules"][top]
    grouped = pack(unit)
    (folder/"grouped.json").write_text(json.dumps(dict(modules={top: grouped})))
    run(folder, "yosys", "-q", "-p",
        f"read_json grouped.json; hierarchy -check -top {top}; check -assert; "
        "write_verilog -noattr compact.v; simplemap; check -assert; write_json restored.json",
        timeout=600)
    restored = json.loads((folder/"restored.json").read_bytes())["modules"][top]
    stats = verify(unit, grouped, restored)
    return dict(**stats, sha256=digest(folder/"compact.v"))
