"""Independent IceStorm min:typ:max audit at the pins used by the legacy packs."""

from decimal import Decimal, InvalidOperation
from math import ceil, floor
import os
from pathlib import Path


PRODUCT = "SB_MAC16_MUL_U_16X16_BYPASS"
RAM = "SB_RAM40_4K"
LOGIC = "LogicCell40"
PARTS = {"hx1k": "tq144", "hx8k": "ct256", "up5k": "sg48"}


def _read(part):
    if part not in PARTS:
        raise ValueError(f"unsupported IceStorm part: {part}")
    root = Path(os.environ["XUMI_ICE_ROOT"]) / "share/fpga-icestorm/chipdb"
    path = root / f"timings_{part}.txt"
    cells = {LOGIC, RAM, PRODUCT, "IO_PAD", "PRE_IO", "PRE_IO_GBUF", "gio2CtrlBuf",
             "GlobalMux", "ClkMux"}
    arcs = {}
    cell = None
    with path.open(encoding="ascii") as source:
        for number, text in enumerate(source, 1):
            fields = text.split()
            if fields[:1] == ["CELL"]:
                cell = fields[1]
            elif cell in cells and fields and fields[0] in ("IOPATH", "HOLD", "SETUP"):
                kind, a, b, *edges = fields
                if len(edges) != (2 if kind == "IOPATH" else 1):
                    raise ValueError(f"{path}:{number}: unexpected transition count")
                key = cell, kind, a, b
                # Some I/O control entries occur more than once. Preserve all
                # characterizations; a missing transition rules out a bound.
                arcs.setdefault(key, []).extend(edges)
    return arcs


def _bounds(arcs, cell, kind, a, b):
    entries = arcs.get((cell, kind, a, b))
    if not entries or any("*" in edge for edge in entries):
        return None
    try:
        values = [tuple(map(Decimal, edge.split(":"))) for edge in entries]
    except InvalidOperation as exc:
        raise ValueError(f"invalid number for {cell} {kind} {a} -> {b}") from exc
    for triple in values:
        if len(triple) != 3 or not all(v.is_finite() for v in triple):
            raise ValueError(f"invalid {cell} {kind} {a} -> {b}")
    return min(map(min, values)), max(map(max, values))


def _delay(arcs, *steps):
    # Round only after combining the two unregistered pad components.
    values = [_bounds(arcs, cell, "IOPATH", a, b) for cell, a, b in steps]
    if None in values:
        return None
    if any(early <= 0 for early, _ in values):
        raise ValueError(f"nonpositive propagation table for {steps}")
    return [floor(sum(pair[0] for pair in values)), ceil(sum(pair[1] for pair in values))]


def clock_segments(part):
    """IceStorm tmedges.txt:166,2533,5706,153,60; not an ICE_GB user net."""
    arcs = _read(part)
    if _bounds(arcs, "gio2CtrlBuf", "IOPATH", "I", "O") != (0, 0):
        raise ValueError(f"{part}: expected the two explicit zero gio2CtrlBuf records")
    spans = {
        "IO_PAD": _delay(arcs, ("IO_PAD", "PACKAGEPIN", "DOUT")),
        "PRE_IO_GBUF": _delay(arcs, ("PRE_IO_GBUF", "PADSIGNALTOGLOBALBUFFER", "GLOBALBUFFEROUTPUT")),
        "gio2CtrlBuf": None,  # No separately characterized positive delay.
        "GlobalMux": _delay(arcs, ("GlobalMux", "I", "O")),
        "ClkMux": _delay(arcs, ("ClkMux", "I", "O")),
    }
    expected = {
        "hx1k": ([1008, 1409], [62, 155], [186, 309]),
        "hx8k": ([1372, 1863], [62, 155], [186, 309]),
        "up5k": ([1106, 4371], [93, 279], [329, 928]),
    }
    if (spans["PRE_IO_GBUF"], spans["GlobalMux"], spans["ClkMux"]) != expected[part]:
        raise ValueError(f"{part}: wrong dedicated pad timing")
    return spans


def _capture(arcs, cell, terminals):
    limits = {}
    for kind in ("SETUP", "HOLD"):
        pins = {}
        for pin, source, clock in terminals:
            bounds = [_bounds(arcs, cell, kind, f"{edge}:{source}", clock)
                      for edge in ("posedge", "negedge")]
            if None not in bounds:
                # Signed limits can legitimately be zero. Both data transitions
                # apply to the chosen clock edge; do not substitute the other edge.
                pins[pin] = ceil(max(high for _, high in bounds))
        limits[kind.lower()] = pins
    return limits


def _memory(arcs, write_edge):
    read = [("RE", "RE", "posedge:RCLK")]
    read.extend((f"R{i}", f"RADDR[{i}]", "posedge:RCLK") for i in range(8))
    write = [("WE", "WE", write_edge)]
    for prefix, terminal, width in (("D", "WDATA", 16), ("N", "MASK", 16), ("W", "WADDR", 8)):
        write.extend((f"{prefix}{i}", f"{terminal}[{i}]", write_edge) for i in range(width))
    limits = _capture(arcs, RAM, read + write)
    limits["tcq"] = {f"Q{i}": _delay(arcs, (RAM, "posedge:RCLK", f"RDATA[{i}]")) for i in range(16)}
    return limits


def _product(arcs):
    # The configured MAC16 is in 16x16 unsigned bypass mode. Its low physical
    # output pins include extra B[odd] -> O[odd-1] arcs not implied by bit weight.
    table = {}
    for op in "AB":
        for i in range(8):
            outputs = {}
            for j in range(16):
                pair = _delay(arcs, (PRODUCT, f"{op}[{i}]", f"O[{j}]"))
                if pair is not None:
                    outputs[f"Q{j}"] = pair
            table[f"{op}{i}"] = outputs
    if sum(map(len, table.values())) != 204 or table["B1"].get("Q0") != [872, 2472]:
        raise ValueError("wrong UP5K multiplier mode or missing physical arc")
    return table


def _late(value):
    if isinstance(value, list):
        return value[1]
    if isinstance(value, dict):
        return {k: _late(v) for k, v in value.items() if k != "hold"}
    return value


def build(device):
    """Return ps intervals for evidenced arcs only; verify maxima against the unchanged pack."""
    part = device["part"]
    arcs = _read(part)
    if device["package"] != PARTS[part] or device["revision"] != "icestorm-20250207-xumi-2":
        raise ValueError("wrong legacy iCE40 package or revision")
    dff = _capture(arcs, LOGIC, [("D", "in0", "posedge:clk")])
    dff["tcq"] = {"Q": _delay(arcs, (LOGIC, "posedge:clk", "lcout"))}
    lut = {f"I{i}": {"O": _delay(arcs, (LOGIC, f"in{i}", "lcout"))} for i in range(4)}
    din = _delay(arcs, ("IO_PAD", "PACKAGEPIN", "DOUT"), ("PRE_IO", "PADIN", "DIN0"))
    dout = _delay(arcs, ("PRE_IO", "DOUT0", "PADOUT"), ("IO_PAD", "DIN", "PACKAGEPIN"))
    old = _memory(arcs, "posedge:WCLK")
    fall = _memory(arcs, "negedge:WCLK")
    cells = {"input": {"comb": {"PAD": {"O": din}}}, "output": {"comb": {"I": {"PAD": dout}}},
             "lut": {"comb": lut}, "dff": dff, "ram_old_256x16": old, "ram_fall_256x16": fall}
    if part == "up5k":
        cells["umul_8x8"] = {"comb": _product(arcs)}

    anchor = (dff["tcq"]["Q"], dff["setup"]["D"], dff["hold"]["D"], lut["I0"]["O"],
              fall["tcq"]["Q0"], fall["setup"]["R0"], fall["hold"]["R0"])
    hx = ([434, 541], 470, 0, [310, 449], [1725, 2147], 204, 57)
    up = ([516, 1391], 1232, 0, [462, 1285], [437, 1179], 385, 106)
    if anchor != (up if part == "up5k" else hx):
        raise ValueError(f"{part}: unexpected register, LUT or memory timing {anchor}")
    for check in ("setup", "hold"):
        if len(old[check]) != 50 or set(fall[check]) != {"RE", *(f"R{i}" for i in range(8))}:
            raise ValueError(f"{part}: incorrect {check} coverage by memory edge")
    if device["timing"]["cells"] != _late(cells):
        raise ValueError(f"{part}: legacy timing disagrees with the device table or adds unproven arcs")
    return cells
