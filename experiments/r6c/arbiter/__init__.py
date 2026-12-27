"""R6c.4 CPU and DMA contention, physical memory and response audit."""
from hashlib import sha256

from .. import firmware as fw
from ..shared import BASE, SIZE
from .bus import Bus
from .effects import compare, control, cpu_traffic, dma_traffic


def _shared(pins):
    # The CPU's architectural rd_data lives alongside the physical RAM read.
    # Alias only on the private copy passed to the shared-memory checker.
    return pins | {"rd_data": pins["mem_rd_data"]}


def audit(rows, profile, final: bytes):
    """Audit the full run, excluding any reset-based RAM scan after CPU exit."""
    if profile not in fw.PROFILES or not rows:
        raise ValueError("expected a nonempty quiet, race or retry trace")
    retry = int(profile == "retry")
    original = fw.data()
    bus = Bus(original, retry)
    for n, (pins, after, before) in enumerate(rows, 1):
        if pins["rst"] != int(n == 1) or (before is None) != (n == 1):
            raise ValueError(f"sample {n}: expected only the initial reset")
        if pins.get("scan", 0) or pins["inject"] != retry:
            raise ValueError(f"sample {n}: wrong scan or inject mode for {profile}")
        if n == 1:
            bus.view(n, _shared(after), "after")
        else:
            bus.step(n, _shared(before), _shared(after))
    bus.drain(len(rows))
    if bool(bus.collisions) != (profile == "race"):
        raise ValueError(f"{profile}: unexpected contention count {bus.collisions}")
    cpu, dma = bus.ports
    cpu_ops = [a for a in bus.accesses if a.owner == "cpu"]
    dma_ops = [a for a in bus.accesses if a.owner == "dma"]
    commands = dma_traffic(dma_ops, retry, original)
    control(rows, commands)
    expected = bytearray(original)
    dst, src = fw.DST-BASE, fw.SRC-BASE
    expected[dst:dst+fw.LENGTH] = original[src:src+fw.LENGTH]
    scratch = cpu_traffic(cpu_ops, profile, expected, commands[-1]["response"])
    compare(bus.memory, expected, "physical replay")
    compare(final, expected, "scan")
    return dict(collisions=bus.collisions, cpu=cpu.summary(), dma=dma.summary(),
                commands=commands, scratch=scratch, guards=SIZE-fw.LENGTH-12-4*bool(scratch),
                memory_sha256=sha256(final).hexdigest(),
                writes=[[a.sample, a.owner, a.address, a.word, a.mask] for a in bus.accesses if a.write])
