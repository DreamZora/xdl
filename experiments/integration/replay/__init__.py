"""Keep 87f's original workload while observing the startup interval and stdin readiness."""
from itertools import groupby
from pathlib import Path

from ...stage87mixed.__main__ import CPUS, schedule
from ...stage87startup import MODES

HERE = Path(__file__).resolve().parent
BUILD = HERE.parent / "build.json"


def paired():
    for (cpu, i), group in groupby(schedule(), key=lambda t: t[:2]):
        tasks = list(group)
        for mode in MODES if (i + CPUS.index(cpu)) % 2 else MODES[::-1]:
            for _, _, case, label in tasks:
                yield cpu, i, case, label, mode
