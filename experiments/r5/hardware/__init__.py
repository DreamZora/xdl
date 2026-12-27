"""Check the same poll and interrupt programs on both native MCU interconnects."""

from pathlib import Path

from ...stage8a.system_netlist import TARGETS
from ...stage8b.mcu import ARCHIVE, SIZE

BASELINE = ARCHIVE / "storage-system-hw.json"
BUSES = ("axi", "ahb", "fast")
PROFILES = ("poll", "irq")


def prepare(work: Path, bus, profile):
    if bus == "axi":
        from ...stage8b.system import prepare as legacy
        return legacy(work, "r6a2", profile)
    if bus in ("ahb", "fast"):
        from ..system import prepare as replacement
        return replacement(work, profile, fast=bus == "fast")
    raise ValueError(f"unsupported bus {bus}")
