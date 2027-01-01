"""Recover the CCGM1A1 upper 20K RAM from gmunpack and die.py connections."""


# Nonzero fields for this mode. Zero fields include NO_CHANGE, local EN/WE,
# non-inverted controls, no output register, no ECC, and disabled B widths.
_MODE = {
    "RAM_cfg_sram_mode": 1,           # split, TDP
    "RAM_cfg_input_config_a0": 4,     # 10-bit write
    "RAM_cfg_output_config_a0": 4,    # 10-bit read
    "RAM_cfg_forward_a0_clk": 0x23,   # CLOCK1 (GLB0)
    "RAM_cfg_forward_b0_en": 3,       # B disabled, not routed
    "RAM_cfg_forward_b0_we": 3,
    "RAM_cfg_sram_delay": 5,
}


def _initializers(data):
    # A physical row interleaves 40 bits of each half. Eight rows make
    # one 320-bit INIT parameter; the first byte holds the lowest bits.
    for index in range(64):
        row = index * 80
        lane = b"".join(data[i:i + 5] for i in range(row, row + 80, 10))
        value = int.from_bytes(lane, "little")
        yield f".INIT_{index:02X}(320'h{value:080x})"


def _instance(view, x, y, name, data):
    def pin(port):
        return view.signal((x, y, "RAM." + port))

    def word(port):
        bits = [pin(f"{port}[{i}]") for i in reversed(range(10))]
        return "{10'b0, " + ", ".join(bits) + "}"

    # CC_BRAM_20K TDP width 10 indexes words with {ADDR[15:7], ADDR[5:4]}.
    addr = [pin(f"ADDRA0[{i}]") if i >= 7 or i in (4, 5) else "1'b0"
            for i in reversed(range(16))]
    connections = [
        f".A_CLK({pin('CLOCK1')})",
        f".A_EN({pin('ENA[0]')})",
        f".A_WE({pin('GLWEA[0]')})",
        ".A_ADDR({" + ", ".join(addr) + "})",
        f".A_DI({word('DIA')})",
        f".A_BM({word('WEA')})",
        f".A_DO({name}_q)",
        ".B_CLK(1'b0), .B_EN(1'b0), .B_WE(1'b0)",
        ".B_ADDR(16'b0), .B_DI(20'b0), .B_BM(20'b0)",
    ]
    view.lines.extend([
        "CC_BRAM_20K #(",
        '  .RAM_MODE("TDP"), .A_WR_MODE("NO_CHANGE"),',
        "  .A_RD_WIDTH(10), .A_WR_WIDTH(10), .B_RD_WIDTH(0), .B_WR_WIDTH(0),",
        "  .A_DO_REG(1'b0), .ECC_EN(1'b0),",
        "  " + ",\n  ".join(_initializers(data)),
        f") {name} (",
        "  " + ",\n  ".join(connections),
        ");",
    ])


def recover(view):
    """Bind all DOA sources before tracing RAM inputs, including feedback."""
    for loc, data in view.init.items():
        if not (0 <= loc[0] < 4 and 0 <= loc[1] < 8 and len(data) == 5120):
            raise ValueError(f"invalid .bram_init geometry at {loc}")
        if loc not in view.rams and any(data):
            raise ValueError(f".bram_init without configuration at {loc}")
        if any(any(data[i:i + 5]) for i in range(5, 5120, 10)):
            raise ValueError(f"nonzero inactive RAM half at {loc}")

    blocks = []
    for loc, cfg in sorted(view.rams.items()):
        if loc not in view.init:
            raise ValueError(f"missing .bram_init at {loc}")
        for field in sorted(_MODE.keys() | cfg.keys()):
            if cfg.get(field, 0) != _MODE.get(field, 0):
                raise ValueError(f"unsupported .bram {loc} {field}={cfg.get(field, 0)}")
        # die.py's RAM_U coordinates, before any nextpnr grid offset.
        x, y = 33 + 32 * loc[0], 1 + 16 * loc[1]
        view.sites.append(("ram_hold_2048x10", x, y, 0))
        name = f"bram_{x}_{y}"
        view.lines.append(f"wire [19:0] {name}_q;")
        for i in range(10):
            view.drive((x, y, f"RAM.DOA[{i}]"), f"{name}_q[{i}]")
        blocks.append((x, y, name, view.init[loc]))

    for block in blocks:
        _instance(view, *block)
