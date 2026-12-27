"""R6c shared-RAM SoC hardware replay and two-core comparison."""
from ...stage8a.system_netlist import TARGETS
from ..firmware import PROFILES

TOP = "DmaSoc"
CORES = {"old": "IrqCore32", "pipe": "PipeCore32"}
NAMES = tuple(f"{core}/{profile}" for profile in PROFILES for core in CORES)
