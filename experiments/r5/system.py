"""AHB version of the native R6a.2 MCU and dual firmware workload."""
from ..stage6a.oracle import vectors_text
from ..stage8b import system as storage
from . import generate, model


def prepare(work, profile, *, rebuild=False, fast=False):
    if profile not in ("irq", "poll"):
        raise ValueError(f"unknown R5 firmware {profile}")
    case = storage.prepare(work, "r6a2", profile, rebuild=rebuild)
    generate.replace(work, case, fast=fast)
    execution = model.trace(case.reference.rom, fast=fast)
    case.samples = len(execution)
    case.ports.vectors = storage._rows(execution, case.reference)
    (work / "vectors.jsonl").write_text(vectors_text(case.ports))
    return case
