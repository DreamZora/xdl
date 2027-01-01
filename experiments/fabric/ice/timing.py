"""Extract maximum cell delays at the pins actually exposed by the sites."""

from decimal import Decimal
from math import ceil


PRODUCT = "SB_MAC16_MUL_U_16X16_BYPASS"


def _arcs(path):
    """Keep rise and fall maxima. A '*' is not a zero-delay observation."""
    arcs = {}
    relevant = {"LogicCell40", "SB_RAM40_4K", "IO_PAD", "PRE_IO", PRODUCT}
    cell = None
    with path.open(encoding="ascii") as stream:
        for line in stream:
            row = line.split()
            if row[:1] == ["CELL"]:
                cell = row[1]
            elif cell in relevant and row and row[0] in ("IOPATH", "SETUP"):
                kind, src, dst, *values = row
                if len(values) != (2 if kind == "IOPATH" else 1):
                    raise ValueError(f"invalid {kind} in {cell}: {line.strip()}")
                maxima = [value.split(":")[-1] for value in values]
                key = cell, kind, src, dst
                if "*" in maxima:
                    arcs[key] = None
                elif arcs.get(key, 0) is not None:
                    delay = max(map(Decimal, maxima))
                    arcs[key] = max(arcs.get(key, delay), delay)
    return arcs


def cell_timing(path, multiply):
    arcs = _arcs(path)

    def data(cell, src, dst):
        delay = arcs.get((cell, "IOPATH", src, dst))
        return delay if delay is not None and delay > 0 else None

    def setup(cell, pin, clock, when="posedge"):
        # Both data transitions must be characterized for the active clock edge.
        values = [arcs.get((cell, "SETUP", f"{edge}:{pin}", f"{when}:{clock}"))
                  for edge in ("posedge", "negedge")]
        return None if None in values else max(values)

    def collect(pairs):
        return {pin: ceil(value) for pin, value in pairs if value is not None}

    def comb(cell, inputs, outputs):
        table = {}
        for pin, src in inputs.items():
            delays = collect((key, data(cell, src, dst)) for key, dst in outputs.items())
            if delays:
                table[pin] = delays
        return {"comb": table}

    # The FF site programs I0 as a wire. LogicCell40's in0 setup already
    # includes that LUT, so the combinational LUT delay is not added again.
    lc = "LogicCell40"
    cells = {
        "lut": comb(lc, {f"I{i}": f"in{i}" for i in range(4)}, {"O": "lcout"}),
        "dff": {
            "setup": collect([("D", setup(lc, "in0", "clk"))]),
            "tcq": collect([("Q", data(lc, "posedge:clk", "lcout"))]),
        },
    }
    # Unregistered data pads cross both components; the dedicated global
    # clock pad takes a different path and has no such composite arc.
    for kind, src, dst, pad, pre in (
        ("input", "PAD", "O", ("PACKAGEPIN", "DOUT"), ("PADIN", "DIN0")),
        ("output", "I", "PAD", ("DIN", "PACKAGEPIN"), ("DOUT0", "PADOUT")),
    ):
        delays = data("IO_PAD", *pad), data("PRE_IO", *pre)
        if None not in delays:
            cells[kind] = {"comb": {src: {dst: ceil(sum(delays))}}}

    ram = "SB_RAM40_4K"
    # Do not reuse rising-edge checks for a falling-edge write strobe.
    read = {"RE": setup(ram, "RE", "RCLK")}
    read.update({f"R{i}": setup(ram, f"RADDR[{i}]", "RCLK") for i in range(8)})
    tcq = collect((f"Q{i}", data(ram, "posedge:RCLK", f"RDATA[{i}]")) for i in range(16))
    for mode, edge in (("old", "posedge"), ("fall", "negedge")):
        captures = {**read, "WE": setup(ram, "WE", "WCLK", edge)}
        for name, physical, width in (("W", "WADDR", 8), ("D", "WDATA", 16), ("N", "MASK", 16)):
            for i in range(width):
                captures[f"{name}{i}"] = setup(ram, f"{physical}[{i}]", "WCLK", edge)
        cells[f"ram_{mode}_256x16"] = {"setup": collect(captures.items()), "tcq": tcq}
    if multiply:
        # Both output selects are 3; MODE_8x8 and all registers are off.
        # Preserve B[odd] -> O[odd-1] arcs present in the physical library.
        cells["umul_8x8"] = comb(
            PRODUCT,
            {f"{op}{i}": f"{op}[{i}]" for op in ("A", "B") for i in range(8)},
            {f"Q{i}": f"O[{i}]" for i in range(16)},
        )
    return {"source": f"IceStorm 20250207 {path.name} max, edge-specific, ps", "cells": cells}
