"""Maximum device-pin delays for the modes exposed by this data pack, in ps."""

import die

from .ram import _ports


def _worst(*values):
    # Each kind can land on either CPE half. A missing candidate must
    # invalidate the bound rather than selecting the remaining faster half.
    return None if None in values else max(values)


def _total(*values):
    return None if None in values else sum(values)


def _known(values):
    return {name: value for name, value in values.items() if value is not None}


def cell_timing(table):
    def delay(name):
        row = table.get(name)
        if row is None or row.rise.min == 123456:
            return None
        if row.rise.max <= 0 or row.fall.max <= 0:
            return None
        return max(row.rise.max, row.fall.max)

    def setup(name):
        # chip.convert_ram_delay stores SETUP and HOLD in time1 (rise)
        # and time2 (fall). They are NOT alternative data transitions.
        row = table.get(name)
        return row.rise.max if row is not None and row.rise.min != 123456 else None

    def comb(inputs, output):
        return {"comb": {pin: {output: ps} for pin, ps in _known(inputs).items()}}

    # cpe._tree maps the first two inputs of the upper and lower subtrees.
    # The DFF forwards only the first input through its own subtree to D.
    # _SEQ_CLK_FFn_Q already contains the intrinsic FF propagation delay.
    lut = {}
    capture = []
    launch = []
    for half, first in ((1, 5), (2, 1)):
        for i in (0, 1):
            lut[half, i] = delay(f"_ARBLUT_IN{first+i}_OUT{half}")
        capture.append(delay(f"_SEQ_IN{first}_FF{half}_D"))
        launch.append(_total(delay(f"_SEQ_CLK_FF{half}_Q"), delay(f"Q{half}_OUT{half}")))

    # The hard memory and output sites include the adjacent CPE bridges.
    # These paths do not reappear as switches in the routing graph.
    bridge = {1: delay("_ARBLUT_IN5_RAM_O1"), 2: delay("_ARBLUT_IN1_RAM_O2")}
    links = {p.name: p.pin_num for p in die.get_pins_constraint("RAM_U", "RAM", "RAM")}
    # Non-ECC, non-pipelined A0: address, data, enable, global write, bit mask.
    checks = {"A": 1, "D": 3, "EN": 5, "WE": 7, "M": 9}
    ram_setup, ram_tcq = {}, {}
    for pin, physical in _ports():
        if pin is None:
            continue
        half = links[physical]
        if pin.startswith("Q"):
            ram_tcq[pin] = _total(delay("RAM_NOECC_IOPATH_2"), delay("del_special_RAM_I"),
                                  delay(f"_ARBLUT_RAM_I{half}_OUT{half}"))
        else:
            group = pin if pin in ("EN", "WE") else pin[0]
            ram_setup[pin] = _total(bridge[half], setup(f"RAM_NOECC_SETUPHOLD_{checks[group]}"))

    # io.sites aliases both unregistered input taps. Dedicated reference
    # clocks always use IN1, CLK_REF0 and the GLB0 bypass (no PLL).
    tap1 = delay("io_sel_GPIO_IN_IN1")
    pad = _total(delay("del_IBF"), _worst(tap1, delay("io_sel_GPIO_IN_IN2")))
    reference = _worst(*(delay(f"clkin_CLK{i}_CLK_REF0") for i in range(4)))
    clock = _total(delay("del_IBF"), tap1, reference, delay("glbout_CLK_REF_OUT0_GLB0"))
    out = _total(bridge[1], delay("io_sel_OUT1_GPIO_OUT"), delay("del_OBF"))
    return {
        "source": "Peppercorn 1.15 worst_spd, per-arc maxima across CPE halves and clock pads, ps",
        "cells": {
            "lut": comb({f"I{i}": _worst(lut[1, i], lut[2, i]) for i in (0, 1)}, "O"),
            "dff": {
                "setup": _known({"D": _total(_worst(*capture), setup("del_Setup_D_L"))}),
                "tcq": _known({"Q": _worst(*launch)}),
            },
            "input": comb({"PAD": pad}, "O"),
            "clock": comb({"PAD": clock}, "O"),
            "output": comb({"I": out}, "PAD"),
            "ram_hold_2048x10": {"setup": _known(ram_setup), "tcq": _known(ram_tcq)},
        },
    }
