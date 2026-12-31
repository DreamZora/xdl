"""Recover the original R4c and R6a.2 memory workloads without an Xumi compiler."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from struct import pack
from types import SimpleNamespace
from typing import NamedTuple

from ...interrupts import firmware as devices, system as irq
from ...mcu import audit, firmware as poll, system as board
from ...stage6a.oracle import vectors_text

ROM, RAM, SIZE = 0x80000000, 0x80000400, 1024
ARCHIVE = Path(__file__).resolve().parents[3] / "docs/measurements"
REPORTS = {"r4c": "mcu-r4c.json", "r6a2": "rv32-r6a2.json"}
PROFILES = {"r4c": ("basic", "full", "moved", "reboot", "scale", "scale_plus"),
            "r6a2": ("irq", "moved", "poll", "poll_moved")}


class Event(NamedTuple):
    sample: int
    port: str
    op: str
    address: int
    mask: int
    data: int
    response: int


@dataclass(frozen=True)
class Case:
    stage: str
    profile: str
    io_base: int
    samples: int
    resets: tuple[int, ...]
    rom: bytes
    ram: bytes
    final: bytes
    events: tuple[Event, ...]


def _events(rows, resets):
    # The watchdog reset suppresses an offered fetch. Decode each boot from
    # its reset edge so the AXI checker never counts it as an accepted read.
    for start, end in zip(resets, (*resets[1:], len(rows)+1)):
        boot = rows[start-1:end-1]
        for port in ("s0", "s1", "m1"):
            requests, replies = [], []
            for n, (pins, _, before) in enumerate(boot[1:], start+1):
                wires = pins | before
                accepted = {ch for ch in ("ar", "aw", "w", "r", "b")
                            if wires[f"{port}_{ch}valid"] and wires[f"{port}_{ch}ready"]}
                if ("aw" in accepted) != ("w" in accepted):
                    raise ValueError(f"sample {n} {port}: expected paired AW and W")
                if accepted & {"ar", "aw"}:
                    requests.append(n)
                if accepted & {"r", "b"}:
                    replies.append(n)
            transfers = audit._transactions(port, boot)
            for n, done, item in zip(requests, replies, transfers, strict=True):
                if port == "m1":
                    if not item[4]:  # Exclude successful peripheral traffic.
                        continue
                elif done != n+1:
                    raise ValueError(f"sample {n} {port}: response at {done}, expected {n+1}")
                yield Event(n, port, *item)


def _digest(data):
    return sha256(data).hexdigest()


def golden(stage, profile, *, work=None):
    """Use reviewed words, optionally rebuilding the original ELF under work."""
    if profile not in PROFILES.get(stage, ()):
        raise ValueError(f"unknown MCU configuration {stage}/{profile}")
    record = json.loads((ARCHIVE / REPORTS[stage]).read_text())["projects"][profile]
    meta = record["firmware"]
    base = 0x2000 if profile.endswith("moved") else 0x1000
    if stage == "r4c":
        fw, args = poll, dict(full=profile != "basic", io_base=base)
        signature = pack("<II", 1, 0x321)
    else:
        fw, args = devices, dict(io_base=base, polling=profile.startswith("poll"))
        signature = pack("<12I", 1, 11, 1, 11, 2, 11, 2, 3, 0, 7, 0, 0x5a)
    image = fw.expected(**args)
    if work is not None:
        image, _ = fw.build(Path(work) / stage / profile, **args)
    if ((meta["entry"], meta["exit_addr"], meta["io_base"]) != (ROM, RAM, base)
            or len(image) > SIZE or len(image) != meta["image_bytes"]
            or _digest(image) != meta["image_sha256"]
            or any(_digest((fw.HERE / file).read_bytes()) != digest
                   for file, digest in meta["sources"].items())):
        raise ValueError(f"{stage}/{profile}: firmware drift")
    if stage == "r4c":
        reboot = profile == "reboot"
        rows = board.trace("full" if reboot else profile, image, reboot=reboot)
    else:
        rows = irq.trace(image, base)
    vectors = vectors_text(SimpleNamespace(vectors=rows))
    if len(rows) != record["samples"] or _digest(vectors.encode()) != record["vectors_sha256"]:
        raise ValueError(f"{stage}/{profile}: reference trace drift")
    resets = tuple(n for n, (pins, _, _) in enumerate(rows, 1) if pins["rst"])
    events = tuple(sorted(_events(rows, resets)))
    return Case(stage, profile, base, len(rows), resets, image.ljust(SIZE, b"\0"), bytes(SIZE),
                signature.ljust(SIZE, b"\0"), events)


def _check_bytes(label, base, actual, expected):
    if len(actual) != SIZE:
        raise ValueError(f"{label}: expected {SIZE} bytes, got {len(actual)}")
    for offset, (got, want) in enumerate(zip(actual, expected, strict=True)):
        if got != want:
            raise ValueError(f"{label} {base+offset:#x}: expected {want:#04x}, got {got:#04x}")


def _apply(event, rom, ram, limit):
    """Word-level replay with widened byte strobes, independent of board.Memory."""
    n, port, op, addr, mask, data, response = event
    label = f"sample {n} {port} {addr:#x}"
    if port not in ("s0", "s1"):
        raise ValueError(f"{label}: expected a memory port")
    base = ROM if port == "s0" else RAM
    offset = addr - base
    if offset % 4 or not 0 <= offset < SIZE:
        raise ValueError(f"{label}: unaligned or outside window")
    if response or op not in (("F",) if port == "s0" else ("R", "W")):
        raise ValueError(f"{label}: invalid {op} or response {response}")
    if not 0 <= mask <= 15 or (op != "W" and mask):
        raise ValueError(f"{label}: invalid byte mask {mask}")
    block = rom if port == "s0" else ram
    value = int.from_bytes(block[offset:offset+4], "little")
    if op != "W":
        if data != value:
            raise ValueError(f"{label}: expected {data:#010x}, read {value:#010x}")
    else:
        if offset >= limit:
            raise ValueError(f"{label}: guard write")
        bits = sum(0xff << (8*i) for i in range(4) if mask & (1 << i))
        ram[offset:offset+4] = ((value & ~bits) | (data & bits)).to_bytes(4, "little")


def replay(case, *, rom=None, ram=None, final=None):
    """Check optional candidate images and reconstruct the complete final RAM."""
    rom = case.rom if rom is None else rom
    ram = bytearray(case.ram if ram is None else ram)
    _check_bytes("ROM", ROM, rom, case.rom)
    _check_bytes("initial RAM", RAM, ram, case.ram)
    errors, accesses = [], []
    previous = 0
    for event in case.events:
        if not previous <= event.sample <= case.samples or event.sample in case.resets:
            raise ValueError(f"sample {event.sample}: unexpected transfer order or reset")
        previous = event.sample
        if event.port == "m1":
            errors.append(event[2:])
        else:
            _apply(event, rom, ram, 8 if case.stage == "r4c" else 48)
            if event.port == "s1":
                accesses.append(event)
    # Final bytes alone cannot reveal a missing zero byte or store of ID zero.
    if case.stage == "r4c":
        scratch = [("W", RAM+4, 15), ("R", RAM+4, 0)]
        pattern = scratch * len(case.resets) + [("W", RAM, 15)]
    else:
        pattern = [("W", RAM+k, 15) for k in (44, *range(4, 44, 4), 0)]
    if len(accesses) != len(pattern):
        raise ValueError(f"RAM transfer count: expected {len(pattern)}, got {len(accesses)}")
    for event, want in zip(accesses, pattern):
        if event[2:5] != want:
            raise ValueError(f"sample {event.sample} RAM: expected {want}, got {event[2:5]}")
    base = case.io_base
    expected = [("R", 0x3000-base, 0, 0, 3), ("R", base+0xf00, 0, 0, 2),
                ("W", base+0x24, 1, 7, 2)] if case.stage == "r4c" else []
    if errors != expected * len(case.resets):
        raise ValueError(f"{case.stage}/{case.profile}: unexpected error probes {errors}")
    _check_bytes("replayed RAM", RAM, ram, case.final)
    if final is not None:
        _check_bytes("observed RAM", RAM, final, case.final)
    return bytes(ram)


def _export(case):
    events = [dict(sample=e.sample, memory="rom" if e.port == "s0" else "ram",
                   offset=e.address - (ROM if e.port == "s0" else RAM), write=e.op == "W",
                   mask=e.mask, data=e.data) for e in case.events if e.port != "m1"]
    return dict(stage=case.stage, profile=case.profile, rom=case.rom.hex(), ram=case.ram.hex(),
                final=case.final.hex(), resets=case.resets, events=events)


def summary(*, work=None, export=None):
    report, payload = [], []
    for stage, profiles in PROFILES.items():
        for profile in profiles:
            case = golden(stage, profile, work=work)
            final = replay(case)
            if export is not None:
                payload.append(_export(case))
            report.append(dict(stage=stage, profile=profile, samples=case.samples,
                               fetches=sum(e.op == "F" for e in case.events),
                               reads=sum(e.port == "s1" and e.op == "R" for e in case.events),
                               writes=sum(e.port == "s1" and e.op == "W" for e in case.events),
                               errors=sum(e.port == "m1" for e in case.events),
                               rom_sha256=_digest(case.rom), final_sha256=_digest(final)))
    if export is not None:
        Path(export).write_text(json.dumps(payload, separators=(",", ":")) + "\n")
    return report
