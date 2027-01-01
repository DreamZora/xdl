"""CCGM1A1 split TDP RAM, 2048 x 10, no ECC, output held on writes."""

import die

from .cpe import bridge
from .layout import field, ram_cfg, ram_init


def _ports():
    # Port A is active on EN. WE selects write instead of read; each
    # active-high WEA bit permits one corresponding bit to change.
    yield "EN", "ENA[0]"
    yield "WE", "GLWEA[0]"
    # The 10-bit mode addresses a word with {ADDRA0[15:7], ADDRA0[5:4]}.
    # Tie the five unused hard pins low in their dedicated CPEs.
    addr = {pin: f"A{i}" for i, pin in enumerate((4, 5, *range(7, 16)))}
    for i in range(16):
        yield addr.get(i), f"ADDRA0[{i}]"
    for i in range(10):
        yield f"M{i}", f"WEA[{i}]"
        yield f"D{i}", f"DIA[{i}]"
        yield f"Q{i}", f"DOA[{i}]"


def _site(db, x, y):
    # Upper RAM anchors have their own 4 x 8 address space on the die.
    bx, by = die.get_bitstream_tile(x, y)
    col, row = (bx - 17) // 16, (by - 1) // 8
    cfg = ram_cfg(col, row)
    # RamBitDatabase offsets in the 27-byte record. All other fields
    # default to zero, including A0 NO_CHANGE, output register and ECC.
    writes = field(cfg + 16, 8, 0x23)  # A0 clock from CLOCK1 = GLB0
    writes += field(cfg + 72, 8, 3)   # B0 enable held low
    writes += field(cfg + 80, 8, 3)   # B0 write held low
    writes += field(cfg + 112, 2, 1)  # Split, TDP
    writes += field(cfg + 114, 3, 4)  # A0 write width 10
    writes += field(cfg + 127, 3, 4)  # A0 read width 10
    writes += field(cfg + 200, 6, 5)  # SRAM delay

    pins = {"CLK": db.wire(die.PLL_X_POS, die.PLL_Y_POS, "GLBOUT.GLB0")}
    resources = {db.resource(x, y, "RAM")}
    links = die.get_pins_constraint(die.get_tile_type(x, y), "RAM", "RAM")
    by_name = {link.name: link for link in links}
    for port, pin in _ports():
        link = by_name[pin]
        # RAM_OUTPUT refers to a CPE output, not to a memory output.
        to_ram = link.output == die.RAM_OUTPUT
        if to_ram == pin.startswith("DOA"):
            raise ValueError(f"unexpected direction for {pin} at ({x}, {y})")
        wire, resource, settings = bridge(
            db, x + link.rel_x, y + link.rel_y, link.pin_num, to_ram,
            value=0 if port is None else None,
        )
        if port is not None:
            pins[port] = wire
        # DIA and DOA share the two directions of the same local bridge.
        resources.add(resource)
        writes.extend(settings)

    # Reserve the whole block, use half 0 only. Every 80-bit frame group
    # holds four consecutive words of half 0 followed by four of half 1.
    base = ram_init(col, row)
    return {
        "name": f"RAM_X{col}Y{row}_H", "kind": "ram_hold_2048x10",
        "x": x, "y": y, "pins": pins, "resources": sorted(resources),
        "writes": sorted(set(writes)),
        "params": [[2 * (base + group * 80 + i) + 1]
                   for group in range(512) for i in range(40)],
    }


def sites(db):
    for y in range(die.max_row() + 1):
        for x in range(die.max_col() + 1):
            if die.is_ram_u(x, y):
                yield _site(db, x, y)
