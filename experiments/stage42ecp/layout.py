"""Track each of the 16 live data bits through the registered DP16KD write port."""
from ..stage39b.shared import require, word

PARAMS = dict(ASYNC_RESET_RELEASE="SYNC", CLKAMUX="CLKA", CLKBMUX="CLKB", CSDECODE_A="0b000",
              CSDECODE_B="0b000", DATA_WIDTH_A=f"{36:032b}", DATA_WIDTH_B=f"{36:032b}",
              GSR="DISABLED", REGMODE_A="NOREG", REGMODE_B="NOREG", RESETMODE="SYNC")
PINS = dict(CEA="1", OCEA="0", OCEB="1", RSTA="0", WEA="1", WEB="0", ADA4="0",
            **{f"CS{port}{i}": "0" for port in "AB" for i in range(3)})
LANES = ("A0", "A9", "B0", "B9")


def location(row, lane):
    # Each of 64 INITVAL fields holds eight 36-bit words in pairs of padded 18-bit halves.
    return f"INITVAL_{row//8:02X}", 40*(row % 8) + (0, 9, 20, 29)[lane]


def blocks(module):
    return {n: v for n, v in module["cells"].items() if v["type"] == "DP16KD"}


def inspect(mapped, depth, variant, routed=None):
    ports = {n: p["bits"] for n, p in mapped["ports"].items()}
    cells = mapped["cells"].values()
    regs = {v["connections"]["Q"][0]: v for v in cells if v["type"] == "TRELLIS_FF"}
    users = {bit for v in cells for key, field in v["connections"].items()
             if v["port_directions"][key] == "input" for bit in field}
    users.update(b for p in mapped["ports"].values() if p["direction"] == "output" for b in p["bits"])

    def source(wire):
        reg = regs[wire]
        pins = reg["connections"]
        require(pins["CLK"] == ports["clk"] and pins["LSR"] == ["0"]
                and reg["parameters"]["CEMUX"].strip() == "1"
                and reg["parameters"]["CLKMUX"] == "CLK", "write input register")
        return pins["DI"][0]

    rams = blocks(mapped)
    require(len(rams) == 4, "wrong DP16KD count")
    if routed:
        require(blocks(routed).keys() == rams.keys(), "routed block mismatch")
    layout = {}
    for name, ram in sorted(rams.items()):
        p = ram["parameters"]
        require({k: v for k, v in p.items() if not k.startswith("INITVAL_")} == PARAMS
                and len(p) == 64+len(PARAMS), "unknown RAM parameters")
        for i in range(64):
            value = p[f"INITVAL_{i:02X}"]
            require(len(value) == 320 and set(value) <= set("01"), "incomplete INITVAL")
        if routed:
            physical = routed["cells"][name]["parameters"]
            require(all(physical[k] == v for k, v in p.items()), "changed RAM parameters in route")
        pins = {k: v[0] for k, v in ram["connections"].items()}
        ce = "1" if variant == "forward_il" else ports["re"][0]
        require(all(pins[k] == v for k, v in PINS.items()) and
                pins["CLKA"] == pins["CLKB"] == ports["clk"][0] and
                pins["RSTB"] == ports["rst"][0] and pins["CEB"] == ce, "RAM controls")
        require([pins[f"ADB{i}"] for i in range(14)] == ["0"]*5 + ports["raddr"] + ["0"]*(depth == 256),
                "read address")
        require([source(pins[f"ADA{i}"]) for i in range(5, 5+len(ports["waddr"]))] == ports["waddr"]
                and (depth == 512 or pins["ADA13"] == "0"), "write address")
        require({k[2:] for k, v in pins.items() if k.startswith("DO") and v in users} == set(LANES)
                and {k[2:] for k, v in pins.items() if k.startswith("DI") and v != "x"} == set(LANES),
                "changed active lanes")
        layout[name] = []
        for lane, suffix in enumerate(LANES):
            data_bit = ports["wdata"].index(source(pins["DI"+suffix]))
            layout[name].append(data_bit)
            for row in range(depth):
                field, offset = location(row, lane)
                if int(p[field][-1-offset]) != (word(row) >> data_bit) & 1:
                    raise ValueError(f"{name} {field}[{offset}] row {row} data bit {data_bit}")
    require(sorted(i for group in layout.values() for i in group) == list(range(16)),
            "missing or duplicate data bits")
    return layout
