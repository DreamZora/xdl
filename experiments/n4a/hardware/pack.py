"""Reduce Icarus elaboration work by packing parallel one-bit Yosys cells.

Pack equal-kind lanes sharing scalar controls. Independent enabled flops
may instead use a submodule with an enable vector. Require simplemap and
flatten to recover every primitive, connection, output and initial bit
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


def lane_module(width, value):
    """Preserve every independent write enable inside a small vector port."""
    ports = dict(C=dict(direction="input", bits=[2]))
    for i, name in enumerate(("D", "E", "Q")):
        start = 3+width*i
        ports[name] = dict(direction="output" if name == "Q" else "input",
                           bits=list(range(start, start+width)))
    init = {} if value == "x" else dict(init=value*width)
    names = {k: dict(hide_name=0, bits=p["bits"], attributes=init if k == "Q" else {})
             for k, p in ports.items()}
    cells = {}
    for i in range(width):
        pins = {k: [v["bits"][0 if k == "C" else i]] for k, v in ports.items()}
        cells[f"u{i}"] = dict(type="$_DFFE_PP_", hide_name=0, connections=pins, parameters={}, attributes={})
    return dict(ports=ports, cells=cells, netnames=names, attributes={})


def pack(unit, modules=None):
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
        if modules is not None and kind == "$_DFFE_PP_":
            ctrl = init.get(bit, "x")
        groups[kind, ctrl, level(bit)].append(bit)
    cells, names = {}, {}
    for (kind, ctrl, _), bits in groups.items():
        bits.sort()
        for start in range(0, len(bits), 256):
            outputs = bits[start:start+256]
            width = len(outputs)
            tag = f"g{len(cells)}"
            if isinstance(ctrl, str):
                cell = f"XumiDffe{width}_{ctrl}"
                if cell not in modules:
                    modules[cell] = lane_module(width, ctrl)
                conns = {pin: [prim[b][1][pin] for b in outputs] for pin in ("E", "D")}
                clock, = {prim[b][1]["C"] for b in outputs}
                conns.update(Q=outputs, C=[clock])
                cells["u"+tag] = dict(type=cell, hide_name=0, attributes={}, connections=conns,
                                      parameters={})
                names[tag] = dict(hide_name=0, bits=outputs, attributes={})
                continue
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


def compact(folder, top, source, *, banked=False, runner=None):
    unit = json.loads(source.read_bytes())["modules"][top]
    modules = {}
    grouped = pack(unit, modules if banked else None)
    modules[top] = grouped
    (folder/"grouped.json").write_text(json.dumps(dict(modules=modules)))
    script = (f"read_json grouped.json; hierarchy -check -top {top}; check -assert; "
              "write_verilog -noattr compact.v; simplemap; flatten; check -assert; write_json restored.json")
    if runner is None:  # Standalone N5 packing keeps its original invocation.
        run(folder, "yosys", "-q", "-p", script, timeout=600)
    else:
        runner(folder, "yosys", "-q", "-p", script, timeout=600,
               inputs=["grouped.json"], outputs=["compact.v", "restored.json"])
    restored = json.loads((folder/"restored.json").read_bytes())["modules"][top]
    stats = verify(unit, grouped, restored)
    return dict(**stats, sha256=digest(folder/"compact.v"))


def guarded(text):
    """Skip an idle block of independent enables without changing four-state IF."""
    module = re.compile(r"(?P<header>module XumiDffe(?P<width>\d+)_[01x]\(C, D, E, Q\);\n)"
                        r"(?P<body>.*?)endmodule", re.DOTALL)

    def rewrite(match):
        width = int(match["width"])
        head, *updates = match["body"].split("  always @(posedge C)\n")
        expected = {f"    if (E[{i}]) Q[{i}] <= D[{i}];\n" for i in range(width)}
        if len(updates) != width or set(updates) != expected:
            raise ValueError("unexpected DFFE clock, assignment or enable")
        # |E is true iff at least one enable is 1. With no known 1, every
        # original if(E[i]) skips its NBA, including X and Z enables.
        return (match["header"]+head+"  always @(posedge C) if (|E) begin\n"
                +"".join(updates)+"  end\nendmodule")

    result, count = module.subn(rewrite, text)
    if not count or count != text.count("module XumiDffe"):
        raise ValueError("expected all bank definitions to be rewritten")
    return result
