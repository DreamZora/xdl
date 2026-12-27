"""AHB version of the native R6a.2 MCU and dual firmware workload."""
from dataclasses import replace

from ..interrupts.audit import boundaries
from ..stage6a.oracle import vectors_text
from ..stage8b import mcu, system as storage
from . import ahb, capture
from . import generate, model


def prepare(work, profile, *, rebuild=False, fast=False):
    if profile not in ("irq", "poll"):
        raise ValueError(f"unknown R5 firmware {profile}")
    case = storage.prepare(work, "r6a2", profile, rebuild=rebuild)
    generate.replace(work, case, fast=fast)
    execution = model.trace(case.reference.rom, fast=fast)
    case.samples = len(execution)
    case.ports.vectors = storage._rows(execution, case.reference)
    events = tuple(memory_events(case.rows[:case.samples]))
    case.reference = replace(case.reference, samples=case.samples, events=events)
    (work / "vectors.jsonl").write_text(vectors_text(case.ports))
    return case


def memory_events(rows):
    """Record the memory issue edge from the leaf, not the CPU response edge."""
    for n, (_, _, pins) in enumerate(rows[1:], 2):
        if pins["s0_arvalid"] and pins["s0_arready"]:
            if n == len(rows):
                raise ValueError("missing final ROM response")
            yield mcu.Event(n, "s0", "F", pins["s0_araddr"], 0, rows[n][2]["s0_rdata"], 0)
        if pins["s1_awvalid"] and pins["s1_awready"]:
            yield mcu.Event(n, "s1", "W", pins["s1_awaddr"], pins["s1_wstrb"], pins["s1_wdata"], 0)


def audit(case, rows):
    """Rebuild the memory contents and source windows independently of the DUT."""
    body, scan = rows[:case.samples], rows[case.samples:]
    if len(scan) != mcu.SIZE // 4 or any(pins["scan"] for pins, _, _ in body):
        raise ValueError("incomplete execution or scan")
    blocks = {key: bytearray() for key in storage.PROBES}
    for index, (pins, post, pre) in enumerate(scan):
        if pins["rst"] != 1 or pins["scan"] != 1 or pins["scan_addr"] != index:
            raise ValueError(f"invalid reset scan for word {index}")
        for pin, block in blocks.items():
            if pre[pin] != post[pin]:
                raise ValueError(f"reset changed {pin} word {index}")
            block.extend(post[pin].to_bytes(4, "little"))
    rom, ram = bytes(blocks["probe_rom"]), bytes(blocks["probe_ram"])
    done, stores = ahb.decode(body)
    events = tuple(memory_events(body))
    if events != case.reference.events:
        raise ValueError("unexpected leaf memory schedule")
    mcu.replay(replace(case.reference, events=events), rom=rom, final=ram)
    checks = boundaries(body, case.profile == "poll", requests=("htrans",))
    checks.update(ahb.device_audit(body, case.reference.final))
    return capture(body, done, stores, rom=rom, ram=ram), checks
