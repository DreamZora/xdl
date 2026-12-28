"""Inverse audit of HX1K word placement and the active-low physical write mask."""
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
import re

from ..stage36a.oracle import FAULT_ADDRESS, FAULT_BIT, require, word

# Bit-parallel Boolean evaluation. Enumerate all 16 mask bits, we, rst, waddr[0].
COUNT = 1 << 19
ONES = (1 << COUNT) - 1


def column(index):
    values = (1 << (1 << index)) - 1
    for bit in range(index+1, 19):
        values |= values << (1 << bit)
    return ONES ^ values


COLUMNS = tuple(column(i) for i in range(19))
CONTROLS = {"we": COLUMNS[16], "rst": COLUMNS[17], "waddr[0]": COLUMNS[18],
            **{f"mask[{i}]": COLUMNS[i] for i in range(16)}}


def mask_checks(depth, lanes, masks, enable):
    # Physical writes are 256 x 16 in both cases. For 512 x 8 reads, bit 0
    # of the logical address chooses one member of each adjacent lane pair.
    group = 0
    for channel, bit in enumerate(lanes):
        active = CONTROLS[f"mask[{bit}]"] & CONTROLS["we"] & ~CONTROLS["rst"]
        group |= active
        if depth == 512:
            bank = CONTROLS["waddr[0]"]
            active &= bank if channel & 1 else ~bank
        require(masks[channel] == ONES ^ active, f"MASK[{channel}] does not inhibit bit {bit}")
    require(enable == group, "WCLKE does not match the block's active bits")


def pins(module, routed):
    """Evaluate from RAM pins to top inputs, requiring exactly one write-side register."""
    cells = module["cells"]
    if routed:
        names = {c["connections"]["D_IN_0"][0]: key.removesuffix("$sb_io")
                 for key, c in cells.items() if c["type"] == "SB_IO" and c["connections"]["D_IN_0"]}
    else:
        names = {bit: name if len(p["bits"]) == 1 else f"{name}[{i}]"
                 for name, p in module["ports"].items() if p["direction"] == "input"
                 for i, bit in enumerate(p["bits"])}
    drivers = {bit: c for c in cells.values() for pin in ("O", "Q", "GLOBAL_BUFFER_OUTPUT")
               for bit in c["connections"].get(pin, [])}

    @cache
    def walk(bit, delay, control=False):
        if bit in ("0", "1"):
            return int(bit)*ONES if control else bit
        if bit in names:
            require(delay == 0, f"wrong latency at {names[bit]}")
            return CONTROLS[names[bit]] if control else names[bit]
        cell = drivers[bit]
        kind, p, c = cell["type"], cell["parameters"], cell["connections"]
        if kind == "SB_GB":
            return walk(c["USER_SIGNAL_TO_GLOBAL_BUFFER"][0], delay, control)
        if kind == "SB_DFF":
            require(walk(c["C"][0], 0) == "clk", "write register clock")
            return walk(c["D"][0], delay-1, control)
        require(kind in ("SB_LUT4", "ICESTORM_LC"), f"unsupported driver {kind}")
        if kind == "ICESTORM_LC":
            require(not c["LO"] and not c["COUT"], "unexpected extra logic")
            if p["DFF_ENABLE"] == "1":
                require(not c["SR"] and not c["CEN"] and p["NEG_CLK"] == "0" and
                        walk(c["CLK"][0], 0) == "clk", "write register controls")
                delay -= 1
        bits = [(c[f"I{i}"] or ["0"])[0] for i in range(4)]
        table = int(p["LUT_INIT"], 2)
        if not control:
            # A direct path may have a packed pass-through LUT or constant.
            live = [i for i, b in enumerate(bits) if b != "0"]
            if not live:
                return str(table & 1)
            require(len(live) == 1 and not table & 1 and table >> (1 << live[0]) & 1,
                    "expected a passthrough")
            return walk(bits[live[0]], delay)
        values = [ONES if table & (1 << k) else 0 for k in range(16)]
        for lane in bits:
            test = walk(lane, delay, True)
            values = [(low & ~test) | (high & test)
                      for low, high in zip(values[::2], values[1::2])]
        return values[0]

    return walk


def read_port(block, routed):
    nets = block["connections"]
    if not routed:
        return nets
    return {name: [(nets[f"{name}_{i}"] or ["0"])[0] for i in range(n)]
            for name, n in (("RADDR", 11), ("WADDR", 11), ("WDATA", 16), ("MASK", 16), ("RDATA", 16))} | {
                k: nets[k] for k in ("RCLK", "WCLK", "WCLKE", "RCLKE", "RE", "WE")}


def trace(walk, ports, depth, read_enable):
    for k, expected in dict(WCLK="clk", RCLK="clk", WE="1", RE="1", RCLKE=read_enable).items():
        require(walk(ports[k][0], 0) == expected, f"RAM {k}")
    low = int(depth == 512)
    low_bits = [*range(low, low+8)]
    rbits = low_bits + ([0] if low else [])
    for name, indices, delay in (("RADDR", rbits, 0), ("WADDR", low_bits, 1)):
        expected = [f"{name.lower()}[{i}]" for i in indices] + ["0"]*(11-len(indices))
        require([walk(b, delay) for b in ports[name]] == expected, f"wrong {name} ordering")
    names = [f"wdata[{i}]" for i in range(16)]
    lanes = [names.index(walk(bit, 1)) for bit in ports["WDATA"]]
    mask_checks(depth, lanes, [walk(b, 1, True) for b in ports["MASK"]], walk(ports["WCLKE"][0], 1, True))
    return lanes
