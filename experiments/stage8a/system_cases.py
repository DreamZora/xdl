"""Fix the exact R6a inputs and the first divergence of two bus faults."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from ..interrupts import audit, firmware, generate, system
from ..machine import firmware as traps, generate as old, system as legacy
from ..mcu.replay import files
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT

MEASUREMENTS = ROOT / "docs" / "measurements"
IRQ = MEASUREMENTS / "rv32-r6a2.json"
TRAPS = MEASUREMENTS / "rv32-r6a1.json"


def vectors_hash(rows):
    return sha256(vectors_text(SimpleNamespace(vectors=rows)).encode()).hexdigest()


def require(actual, expected, label):
    for key, value in actual.items():
        if value != expected[key]:
            raise ValueError(f"{label}: {key} differs from R6a")


@dataclass
class Case:
    name: str
    folder: Path
    design: tuple
    rows: list
    narrow: list
    baseline: dict
    report: dict


def prepare(folder, name):
    """Rebuild the ELF, board, headers, configuration and full checked vectors."""
    folder.mkdir()
    if name == "traps":
        previous = json.loads(TRAPS.read_text())["projects"][name]
        design = old.project(folder, name)
        image, info = traps.build(folder / "firmware", 0x1000)
        rows, narrow = legacy.trace(image), []
    else:
        previous = json.loads(IRQ.read_text())["projects"][name]
        design = generate.project(folder, name)
        _, base, polling = generate.config(name)
        image, info = firmware.build(folder / "firmware", base, polling=polling)
        rows, narrow = system.trace(image, base), []
    report = dict(samples=len(rows), sources=files(folder), manifest_sha256=digest(folder / "project.json"),
                  vectors_sha256=vectors_hash(rows))
    require(report, previous, name)
    report["firmware"] = {k: info[k] for k in ("elf_sha256", "image_sha256", "sources")}
    require(report["firmware"], previous["firmware"], name)
    if name != "traps":
        report["observations"] = audit.audit(rows, image, base, polling)
        require(report["observations"], previous["observations"], name)
        if not polling:
            narrow, trap = audit.narrow_claim(image, base)
            report["narrow_claim"] = trap | dict(vectors_sha256=vectors_hash(narrow))
            require(report["narrow_claim"], previous["narrow_claim"], name)
    return Case(name, folder, design, rows, narrow, previous, report)


def byte_fault(case):
    """Drop low address bits at the CPU, keeping the ELF and stimulus unchanged."""
    if case.name == "traps":
        fault = case.baseline["fault"]
        rows = case.rows[:fault["sample"]]
        pc, expected = 0x800000c0, 0x40000003
        source = "MachineCore32.xdl"
    elif case.name == "irq":
        rows = case.narrow
        pc, expected = 0x80000234, 0x1079
        source = "IrqCore32.xdl"
    else:
        raise ValueError("expected original IO address")
    _, post, pre = rows[-1]
    if not pre["trap"] or pre["pc"] != pc or post["mtval"] != expected or post["mcause"] != 5:
        raise ValueError("expected a load access fault with original byte address")
    result = dict(pc=pc, expected=expected, actual=expected & ~3, phase="after", pin="mtval",
                  sample=len(rows), source=source, signal="pending_value", instance="Mcu.soc.core.cpu")
    if case.name == "traps":
        require(result, fault, case.name)
    return rows, result
