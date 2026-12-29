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
    require(len(masks) == len(lanes) == 16, "physical write port width")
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
        if kind in ("SB_DFF", "SB_DFFSR"):
            require(walk(c["C"][0], 0) == "clk", "write register clock")
            value = walk(c["D"][0], delay-1, control)
            if kind == "SB_DFFSR":
                require(control, "unexpected reset on data or address")
                return value & ~walk(c["R"][0], delay-1, True)
            return value
        require(kind in ("SB_LUT4", "ICESTORM_LC"), f"unsupported driver {kind}")
        reset = 0
        if kind == "ICESTORM_LC":
            require(not c["LO"] and not c["COUT"], "unexpected extra logic")
            if p["DFF_ENABLE"] == "1":
                require(not c["CEN"] and p["NEG_CLK"] == "0" and
                        walk(c["CLK"][0], 0) == "clk", "write register controls")
                delay -= 1
                if c["SR"]:
                    require(control and p["ASYNC_SR"] == p["SET_NORESET"] == "0",
                            "expected synchronous clear on mask control")
                    reset = walk(c["SR"][0], delay, True)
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
        return values[0] & ~reset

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


FIELDS = tuple(f"INIT_{i:X}" for i in range(16))


def decode(raw):
    pattern = (r"// RAM TILE (\d+) (\d+)\nSB_RAM40_4K #\(\n(.*?)\n\) ram40_\1_\2 \(\n"
               r"(.*?)\n\);")
    blocks = {}
    for x, y, init, nets in re.findall(pattern, raw, re.S):
        site = f"X{x}/Y{y}/ram"
        fields = re.findall(r"\.(INIT_[0-9A-F])\(256'h([a-f0-9]{64})\)", init)
        require(tuple(k for k, _ in fields) == FIELDS and site not in blocks, "decoded INIT coverage")
        controls = dict(re.findall(r"\.(READ_MODE|WRITE_MODE)\((\d)\)", init))
        pairs = re.findall(r"\.(\w+)\(([^)]+)\)", nets)
        ports = {k: values.strip("{}").split(", ")[::-1] for k, values in pairs}
        widths = dict(WADDR=11, RADDR=11, MASK=16, WDATA=16, RDATA=16,
                      WE=1, WCLKE=1, WCLK=1, RE=1, RCLKE=1, RCLK=1)
        require(len(pairs) == len(widths) and {k: len(v) for k, v in ports.items()} == widths,
                "decoded pin coverage")
        blocks[site] = (dict(fields), controls, ports)
    require(len(blocks) == raw.count("SB_RAM40_4K #("), "missing decoded block")
    return blocks


def raw_pins(raw, routed, pcf):
    # Map decoded net symbols to the physical LC outputs that drive the RAM.
    lanes = {f"X{x}/Y{y}/lc{i}": n for x, y, i, n in re.findall(
        r"/\* FF\s+(\d+)\s+(\d+)\s+(\d+) \*/ (?:assign |always [^;]*? if \([^)]+\) )(\w+) ", raw)}
    drivers = {"0": "1'b0"}
    sinks = {}
    for cell in routed["cells"].values():
        if cell["type"] != "ICESTORM_LC":
            continue
        site = cell["attributes"]["NEXTPNR_BEL"]
        pins = cell["connections"]
        if pins["O"] and site in lanes:
            drivers[pins["O"][0]] = lanes[site]
        for i in range(4):
            for bit in pins[f"I{i}"]:
                sinks.setdefault(bit, set()).add(site)
    usage = {}
    for x, y, i, expr in re.findall(r"/\* LUT\s+(\d+)\s+(\d+)\s+(\d+) \*/ ([^;]+);", raw):
        for name in re.findall(r"\bn\d+\b", expr):
            usage.setdefault(name, set()).add(f"X{x}/Y{y}/lc{i}")
    aliases = dict(re.findall(r"assign (\w+) = /\* LUT[^*]+\*/ (\w+|1'b1);", raw))
    aliases.update(re.findall(r"\*/ assign (\w+) = (\w+);", raw))

    def resolved(net):
        for _ in range(8):
            if net not in aliases:
                return net
            net = aliases[net]
        raise ValueError("long pin alias chain")

    def check(physical, decoded, read_enable, depth):
        expected = {k: [drivers[b] for b in physical[k]] for k in ("MASK", "WDATA", "WADDR", "WCLKE")}
        for key, nets in expected.items():
            require(list(map(resolved, nets)) == list(map(resolved, decoded[key])),
                    f"decoded {key} pin order {nets} {decoded[key]}")
        shift = int(depth == 512)
        address = list(range(shift, 8+shift)) + ([0] if shift else [])
        require(decoded["RADDR"] == [pcf[f"raddr[{i}]"] for i in address] + ["1'b0"]*(3-shift),
                "decoded read address")
        for key, pin in dict(WCLK="clk", RCLK="clk", WE="1", RE="1", RCLKE=read_enable).items():
            require(resolved(decoded[key][0]) == ("1'b1" if pin == "1" else pcf[pin]),
                    f"decoded {key} pin")
        for i, (bit, name) in enumerate(zip(physical["RDATA"], decoded["RDATA"], strict=True)):
            if shift and i & 1:
                require(name.startswith("open_") and bit not in sinks, "used inactive lane")
            else:
                require(bool(sinks.get(bit)) and sinks[bit] == usage.get(name), f"decoded RDATA[{i}]")
    return check


def verify_fields(fields, depth, lanes, source):
    require(set(fields) == set(FIELDS), "incomplete INIT fields")
    reverse = {}
    for field, values in fields.items():
        base = 16 * int(field[-1], 16)
        for offset in range(256):
            lane = offset % 16
            row = base + offset // 16
            if depth == 512:
                row = 2*row + (lane & 1)
            key = row, lanes[lane]
            require(key not in reverse, "duplicate INIT bit")
            if (int(values, 16) >> offset) & 1 != (source[row] >> lanes[lane]) & 1:
                raise ValueError(f"{field}[{offset}] row={row} bit={lanes[lane]}")
            reverse[key] = field, offset
    return reverse


def audit(work: Path, depth: int) -> dict:
    require(depth in (256, 512), "unexpected memory depth")
    image = [int(value, 16) for value in (work/"data.hex").read_text().splitlines()]
    require(image == [word(i) for i in range(depth)], "wrong image")
    mapped = json.loads((work/"mapped.json").read_bytes())["modules"]["Ram"]
    routed = json.loads((work/"routed.json").read_bytes())["modules"]["top"]
    raw = (work/"raw.v").read_text()
    asc = (work/"decoded.asc").read_text()
    pcf = {name: "pin_"+number for _, name, number in
           (line.split() for line in (work/"pins.pcf").read_text().splitlines())}
    check = raw_pins(raw, routed, pcf)
    mapped_pin, routed_pin = pins(mapped, False), pins(routed, True)
    decoded = decode(raw)
    blocks = {k: c for k, c in mapped["cells"].items() if c["type"] == "SB_RAM40_4K"}
    placed = {k: c for k, c in routed["cells"].items() if c["type"] == "ICESTORM_RAM"}
    require(len(blocks) == len(placed) == len(decoded) == depth//256, "block count")
    read_enable = "1" if (work/"ram.il").exists() else "re"
    layout, found, fault = {}, set(), None
    for name, cell in sorted(blocks.items()):
        packed = placed[name+"_RAM"]
        site = packed["attributes"]["NEXTPNR_BEL"]
        fields, mode, decoded_pins = decoded.pop(site)
        require(mode == dict(READ_MODE=str(int(depth == 512)), WRITE_MODE="0"), "wrong read/write mode")
        p = cell["parameters"]
        require(all(int(p[k], 2) == int(v) for k, v in mode.items()) and
                packed["parameters"] == dict(p, NEG_CLK_R="0", NEG_CLK_W="0"), "mode or routed INIT")
        lanes = trace(mapped_pin, read_port(cell, False), depth, read_enable)
        physical = read_port(packed, True)
        require(trace(routed_pin, physical, depth, read_enable) == lanes, "changed lanes")
        check(physical, decoded_pins, read_enable, depth)
        x, y = re.findall(r"\d+", site)
        tile = asc.split(f".ram_data {x} {y}\n")[1].splitlines()[:16]
        require(tile == list(fields.values()) and
                all(p[k] == f"{int(fields[k],16):0256b}" for k in FIELDS), "INIT disagreement")
        reverse = verify_fields(fields, depth, lanes, image)
        require(found.isdisjoint(reverse), "INIT overlaps blocks")
        found.update(reverse)
        probe = (FAULT_ADDRESS, FAULT_BIT)
        if probe in reverse:
            key, offset = reverse[probe]
            changed = dict(fields)
            changed[key] = f"{int(changed[key], 16) ^ (1 << offset):064x}"
            try:
                verify_fields(changed, depth, lanes, image)
            except ValueError as error:
                require(str(error) == f"{key}[{offset}] row={probe[0]} bit={probe[1]}", str(error))
                fault = dict(site=site, error=str(error))
            else:
                raise ValueError("missed flipped INIT bit")
        layout[site] = dict(lanes=lanes, init_sha256=sha256("".join(tile).encode()).hexdigest())
    require(fault and found == {(i, k) for i in range(depth) for k in range(16)}, "incomplete INIT")
    return dict(bits=len(found), blocks=layout, active_low_mask=True, controls=COUNT,
                read_enable=read_enable, fault=fault)
