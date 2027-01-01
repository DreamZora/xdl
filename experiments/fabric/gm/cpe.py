"""Two-input logic, independent rising-edge registers and hard-block bridges."""

import die

from .layout import field, tile


def _base(db, x, y):
    # Each latch tile starts with four 80-bit CPEs in column order.
    if not die.is_cpe(x, y):
        raise ValueError(f"no CPE at {x},{y}")
    return tile(x, y) + 80 * (db.device.get_tile_info(x, y).prim_index - 1)


def _tree(base, half, registered=False):
    # Project Peppercorn's TileBitDatabase::add_cpe numbers the lower
    # tree 1 and upper tree 2. Use the first LUT2 of the selected tree.
    # The final stage on the lower tree must also bypass COMBIN.
    if half == 1:
        truth, pin = base + 8, 5                       # INIT_L02
        writes = field(base + 20, 4, 0xA)              # INIT_L11 = L02
        writes += field(base + 24, 4, 0xC)             # INIT_L20 = L11
        writes += field(base + 34, 1, 0)              # IN6, not PINY1
    elif half == 2:
        truth, pin = base, 1                           # INIT_L00
        writes = field(base + 16, 4, 0xA)              # INIT_L10 = L00
        writes += field(base + 32, 1, 0)              # IN2, not PINY1
        if registered:
            writes += field(base + 55, 1, 1)          # DIN2 = COMBOUT2
            writes += field(base + 63, 1, 0)          # disable bridge mux
    else:
        raise ValueError(f"invalid CPE half {half}")
    # C_O1 / C_O2 select DOUT (0) or COMBOUT (3).
    writes += field(base + 59 + 2 * (half - 1), 2, 0 if registered else 3)
    return truth, pin, writes


def bridge(db, x, y, pin_num, to_ram, value=None):
    """Return (wire, resource, writes) for one direction of a RAMIO pair.

    A single half may carry both directions. The LUT goes to RAM_O or
    IOSEL, while the independently enabled RAM_I drives the fabric OUT.
    Both calls claim the same half; the enclosing site owns it only once.
    """
    base = _base(db, x, y)
    if pin_num not in (1, 2):
        raise ValueError(f"invalid bridge half {pin_num}")
    resource = db.resource(x, y, f"CPE{pin_num}")
    if not to_ram:
        if value is not None:
            raise ValueError("RAM_I cannot be tied by a CPE")
        wire = db.wire(x, y, f"CPE.OUT{pin_num}")
        return wire, resource, field(base + 72 + pin_num - 1, 1, 1)

    truth, pin, writes = _tree(base, pin_num)
    writes += field(base + 74 + pin_num - 1, 1, 1)
    if value is None:
        wire = db.wire(x, y, f"CPE.IN{pin}")
        writes += field(truth, 4, 0xA)
    elif value in (0, 1):
        wire = None
        writes += field(truth, 4, 0xF if value else 0)
    else:
        raise ValueError(f"invalid bridge tie {value}")
    return wire, resource, writes


def sites(db):
    """Conservative packing: one logic site per CPE, sharing neither half."""
    for y in range(1, 129):
        for x in range(1, 161):
            base = _base(db, x, y)
            # Spread the loads across the upper and lower input planes.
            half = 2 if (x + y) % 2 == 0 else 1
            suffix = "U" if half == 2 else "L"
            info = {
                "x": x, "y": y,
                "resources": [db.resource(x, y, f"CPE{i}") for i in (1, 2)],
            }
            truth, pin, writes = _tree(base, half)
            first = db.wire(x, y, f"CPE.IN{pin}")
            second = db.wire(x, y, f"CPE.IN{pin + 1}")
            out = db.wire(x, y, f"CPE.OUT{half}")
            yield {
                **info, "kind": "lut", "name": f"X{x}Y{y}/CPE_LT_{suffix}",
                "pins": {"I0": first, "I1": second, "O": out},
                "writes": writes,
                # IN1 or IN5 is the least significant LUT2 address bit.
                "params": [field(truth + i, 1, 1) for i in range(4)],
            }

            # Forward D through the LUT. EN is tied high, asynchronous
            # RES and SET are inactive. No FF_INIT or power-up guarantee.
            _, _, writes = _tree(base, half, registered=True)
            writes += field(truth, 4, 0xA)
            writes += field(base + 64, 2, 2)          # non-inverted CLK
            writes += field(base + 66, 6, 0x3F)       # EN, RES, SET
            writes += field(base + 76, 4, 0)          # FF, no alternate clocks
            yield {
                **info, "kind": "dff", "name": f"X{x}Y{y}/CPE_FF_{suffix}",
                "pins": {"D": first, "CLK": db.wire(x, y, "CPE.CLK"), "Q": out},
                "writes": writes,
            }
