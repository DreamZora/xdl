"""Single-ended, unregistered FBGA324 pads and direct clock references."""

import die

from .cpe import bridge
from .layout import die_cfg, field, tile


# Pad.bank is the *die* bank index from chip.py, not the package compass
# direction. The bank enables occupy two non-contiguous status bytes.
_BANK_BITS = (8, 9, 4, 5, 12, 13, 0, 1, 3)  # N1 N2 E1 E2 W1 W2 S1 S2 CFG


def sites(db):
    pads = db.device.get_package_pads("FBGA324")
    if len({pad.name for pad in pads}) != 162 or len({(p.x, p.y) for p in pads}) != 162:
        raise ValueError("incomplete CCGM1A1 FBGA324 pad map")
    if sorted(p.flags for p in pads if p.flags) != [1, 2, 3, 4]:
        raise ValueError("expected four distinct external clock references")

    # Both unregistered inputs carry GPIO_IN. Bind them before importing
    # the two sets of paths into the surrounding IOES switch boxes.
    for pad in pads:
        db.alias(pad.x, pad.y, "IOSEL.IN2", "IOSEL.IN1")

    pll = die.PLL_X_POS, die.PLL_Y_POS
    for pad in pads:
        x, y = pad.x, pad.y
        if not die.is_gpio(x, y) or not 0 <= pad.bank < len(_BANK_BITS):
            raise ValueError(f"invalid GPIO coordinates or bank for {pad.name}")
        info = {"x": x, "y": y, "pad": pad.name}
        resource = db.resource(x, y, "IO")
        gpio = tile(x, y)
        bank = field(die_cfg(110) + _BANK_BITS[pad.bank], 1, 1)
        # INPUT_ENABLE, one-hot DELAY_IBF tap zero.
        read = bank + field(gpio + 4, 1, 1) + field(gpio + 48, 16, 1)
        yield {
            **info, "name": f"{pad.name}/in", "kind": "input",
            "resources": [resource], "pins": {"O": db.wire(x, y, "IOSEL.IN1")},
            "writes": read,
        }
        if pad.flags:
            # CLKIN.REF0 = pin index, non-inverted. Select the bypassed
            # reference and enable GLB0; no PLL or fabric clock source.
            yield {
                **info, "name": f"{pad.name}/clk", "kind": "clock",
                "resources": [resource, db.resource(*pll, "GLB0")],
                "pins": {"O": db.wire(*pll, "GLBOUT.GLB0")},
                "writes": read + field(die_cfg(96), 4, pad.flags - 1)
                + field(die_cfg(100), 5, 0x10),
            }

        # GPIO_OUT takes IOSEL.OUT1 through a hard-wired neighbouring
        # RAM_O bridge. Reserve that CPE even for a simple output pad.
        constraints = die.get_pins_constraint(die.get_tile_type(x, y), "IOSEL", "IOSEL")
        (port,) = (p for p in constraints if p.name == "OUT1")
        wire, cpe, config = bridge(db, x + port.rel_x, y + port.rel_y, port.pin_num, True)
        # Slow slew, OUT_SIGNAL=1 (not a constant), OE permanently high,
        # one-hot DELAY_OBF tap zero. IOSEL and the GPIO share this tile.
        drive = field(gpio + 1, 1, 1) + field(gpio + 8, 4, 1)
        drive += field(gpio + 16, 3, 1) + field(gpio + 32, 16, 1)
        yield {
            **info, "name": f"{pad.name}/out", "kind": "output",
            "resources": [resource, cpe], "pins": {"I": wire},
            "writes": bank + drive + config,
        }
