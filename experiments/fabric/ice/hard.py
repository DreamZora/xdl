"""Physical hard-block sites for the author-side iCE40 database conversion."""


def _ram(db, x, y):
    # One block spans two rows. HX1K puts WE on the bottom half;
    # the other dies swap halves. Use the actual wire aliases throughout.
    if db.tiles[x, y + 1] != "ramt":
        raise ValueError(f"RAM at {x},{y} lacks its top half")

    def wire(port):
        aliases = [(x, row, "ram/" + port) for row in (y, y + 1)]
        (node,) = [db.wires[key] for key in aliases if key in db.wires]
        return node

    # Clock enables default high. Mode 0 uses only the low 8 address
    # bits and all 16 active-low mask pins. RDATA holds when RE is low.
    pins = {name: wire(name) for name in ("RCLK", "WCLK", "RE", "WE")}
    for name, port, width in (
        ("R", "RADDR", 8), ("W", "WADDR", 8), ("D", "WDATA", 16),
        ("N", "MASK", 16), ("Q", "RDATA", 16),
    ):
        for i in range(width):
            pins[f"{name}{i}"] = wire(f"{port}_{i}")

    writes = [2 * db.bit(x, y, "RamConfig.PowerUp") + (db.device != "1k")]
    # Invert only the physical write clock. The tile owning WCLK changes
    # between dies; infer it from the actual port and verify its companion.
    for row in (y, y + 1):
        write_port = (x, row, "ram/WCLK") in db.wires
        read_port = (x, row, "ram/RCLK") in db.wires
        if write_port == read_port:
            raise ValueError(f"ambiguous clock polarity at RAM tile {x},{row}")
        writes.append(2 * db.bit(x, row, "NegClk") + write_port)
    writes.extend(2 * db.bit(x, y + 1, f"RamConfig.CBIT_{i}") for i in range(4))
    return dict(
        name=f"X{x}Y{y}/ram", kind="ram_fall_256x16", x=x, y=y,
        resources=[db.resource(x, y), db.resource(x, y + 1)],
        pins=pins, writes=writes,
        params=[[2 * db.bram(x, y, addr, bit) + 1]
                for addr in range(256) for bit in range(16)],
    )


def _multiplier(db, x, y, z, fields):
    # Unregistered unsigned MAC16 mode. The upper halves of A and B are
    # unconnected (physical default zero), so the low 16 bits are the full
    # 8x8 product. CBIT locations are not uniform, notably at (0, 15).
    pins = {
        f"{pin}{i}": db.wires[fields[f"{port}_{i}"]]
        for pin, port, width in (("A", "A", 8), ("B", "B", 8), ("Q", "O", 16))
        for i in range(width)
    }
    selects = {"TOPOUTPUT_SELECT_0", "TOPOUTPUT_SELECT_1",
               "BOTOUTPUT_SELECT_0", "BOTOUTPUT_SELECT_1"}
    config = {
        name: db.bit(col, row, "IpConfig." + key)
        for name, (col, row, key) in fields.items() if key.startswith("CBIT_")
    }
    if not selects.issubset(config) or len(set(config.values())) != 25:
        raise ValueError(f"incomplete MAC16 configuration at {x},{y}")
    writes = [2 * bit + (name in selects) for name, bit in config.items()]
    if (x, y) == (25, 10):
        # This IPCON tile only enables the carry passthrough when occupied.
        writes.extend(2 * bit + 1 for bit in db.cascade(25, 14, 0))
    return dict(
        name=f"X{x}Y{y}/mac{z}", kind="umul_8x8", x=x, y=y,
        resources=[db.resource(x, y + i, z) for i in range(4)],
        pins=pins, writes=writes,
    )


def hard_sites(db):
    for (x, y), tile in db.tiles.items():
        if tile == "ramb":
            yield _ram(db, x, y)
    for x, y, z, kind, fields in db.extra:
        if kind == "MAC16":
            yield _multiplier(db, x, y, z, fields)
