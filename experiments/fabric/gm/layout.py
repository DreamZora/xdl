"""CCGM1A1 configuration memory and packet descriptions, no design input."""

import die


COLS, ROWS = 82, 66
TILE_BYTES = 112
RAM_BYTES = 27
INIT_BYTES = 5120
RAM_BASE = COLS * ROWS * TILE_BYTES
INIT_BASE = RAM_BASE + 32 * RAM_BYTES
DIE_BASE = INIT_BASE + 32 * INIT_BYTES
BITS = (DIE_BASE + 22) * 8


def field(addr, width, value):
    if not (0 <= addr < addr + width <= BITS and 0 <= value < (1 << width)):
        raise ValueError(f"invalid field at bit {addr}, width {width}: {value}")
    return [2 * (addr + i) + ((value >> i) & 1) for i in range(width)]


def tile_xy(col, row):
    if not (0 <= col < COLS and 0 <= row < ROWS):
        raise ValueError(f"tile {col},{row} outside configuration grid")
    return (row * COLS + col) * TILE_BYTES * 8


def tile(x, y):
    return tile_xy(*die.get_bitstream_tile(x, y))


def ram_cfg(col, row):
    return (RAM_BASE + (4 * row + col) * RAM_BYTES) * 8


def ram_init(col, row):
    return (INIT_BASE + (4 * row + col) * INIT_BYTES) * 8


def die_cfg(byte):
    # Keep only the reference/global clock muxes and the status payload.
    if 96 <= byte < 108:
        return (DIE_BASE + byte - 96) * 8
    if 110 <= byte < 120:
        return (DIE_BASE + 12 + byte - 110) * 8
    raise ValueError(f"unsupported global configuration byte {byte}")


def command(opcode, data=(), **fields):
    return {
        "prefix": [opcode], "reset": True, "length": 2 if opcode == 0xD2 else 1,
        "header_checksum": True, "data": data, "checksum": True, **fields,
    }


def _frames():
    execute = [0] * 4 + [0x33] + [0] * 4
    yield command(0xD9, [0x10], suffix=execute)  # First die
    yield command(0xDD, [0x80])                  # Last PLL, unused B configuration
    yield command(0xC1, [0] * 12, source=[die_cfg(96), 12], suffix=[0] * 12)

    ram_coords = [(x, y) for y in reversed(range(8)) for x in reversed(range(4))]
    for x, y in ram_coords:
        addr = ram_cfg(x, y)
        used = [addr, RAM_BYTES * 8]
        yield command(0xCE, [x, y], when=used)
        yield command(0xCA, source=[addr, RAM_BYTES], when=used)
    any_ram = [RAM_BASE * 8, 32 * RAM_BYTES * 8]
    yield command(0xDB, [0x20], when=any_ram, suffix=execute)
    for x, y in ram_coords:
        # All-zero initialization must still write an entire selected memory.
        used = [ram_cfg(x, y), RAM_BYTES * 8]
        yield command(0xCE, [x, y], when=used)
        yield command(0xC9, [0, 0], when=used)
        yield command(0xD2, source=[ram_init(x, y), INIT_BYTES], when=used)
    yield command(0xDB, [0], when=any_ram, suffix=execute)

    # Tile data is programmed in two passes: route and pad configuration
    # first, then the four 10-byte CPE records per interior tile. No FF_INIT.
    for logic in (False, True):
        for y in range(ROWS):
            for x in range(COLS):
                interior = 0 < x < COLS - 1 and 0 < y < ROWS - 1
                if logic and not interior:
                    continue
                pad = 40 if interior and not logic else 0
                addr = tile_xy(x, y) + pad * 8
                size = (40 if logic else TILE_BYTES) - pad
                used = [addr, size * 8]
                yield command(0xC8, [x, y], when=used)
                yield command(0xCA, [0] * pad, when=used, source=[addr, size], trim=True)

    yield command(0xDB, [1], when=[die_cfg(110) + 3, 1], suffix=execute)
    yield command(0xDB, [0x13, 0x1F], source=[die_cfg(110), 10], suffix=execute)


def recipe():
    return {"order": "lsb", "crc": "x25", "frames": list(_frames())}
