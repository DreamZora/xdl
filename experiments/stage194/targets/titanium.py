"""Observe board-level declarations, not a Titanium timing or configuration model."""

import re

from .common import check


PART = "Ti60F225C4"


def hyperram(pins):
    check("HyperRAM CK", pins.get("clk_p"), "B7")
    check("HyperRAM CK#", pins.get("clk_n"), "A7")


def inspect(audit):
    text = audit.read("litex", "litex_boards/platforms/efinix_ti60_f225_dev_kit.py")
    model, = re.findall(r'EfinixPlatform\.__init__\(self, "([^"]+)"', text)
    audit.reject("device", "Ti60F225C3", check, "device", model, PART)
    block = text.split('("hyperram", 0,')[1].split("\n    ),")[0]
    pins = dict(re.findall(r'Subsignal\("(clk_[pn])",\s*Pins\("([^"]+)"\)', block))
    missing = pins.copy()
    del missing["clk_n"]
    audit.reject("HyperRAM CK#", None, hyperram, missing)
    hyperram(pins)
    return dict(board_model=model, board_clock_pair=pins, required_model=PART,
                device_data="missing", bit_mapping="missing")
