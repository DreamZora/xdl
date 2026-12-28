"""Tie stage 88c's release artifacts to the inputs actually replayed by Icarus."""
from pathlib import Path

from ..stage88map import FORMATS, SYSTEMS

HERE = Path(__file__).resolve().parent
PROGRAMS = dict(rc2="d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168",
                trial="937b7c151028fc841d321a50acf7ade028c00c26cc7b23cc82b661785d767088")
OUTPUTS = [*FORMATS, "map", "netmap", "ir", "timing"]
