"""Independent audit of ConvDmaSoc memory traffic from reset to exit."""
from hashlib import sha256

from ...n4a import layout
from ...r6c import MASTER, SLAVE, protocol
from ...r6c.arbiter import _shared
from ...r6c.arbiter.bus import Bus, check
from ...r6c.arbiter.effects import verify, word
from .. import firmware
from ..control import BASE, SIZE
from .plan import Commands, OPERANDS


def dma_traffic(accesses, commands):
    """Match every physical word, including writes later overwritten by a retry."""
    initial, expected = layout.initial(), layout.expected()
    cursor = 0
    for cmd in commands:
        # Last beat can carry fewer than four active lanes. The rounded input
        # word still includes the original sentinel bytes, unlike output WDATA.
        writes = [(0x200, 16)] if cmd["error"] else [(0x200, 700), (0x500, 175)]
        for writing, spans in ((False, OPERANDS), (True, writes)):
            count = sum((n+3)//4 for _, n in spans)
            group = accesses[cursor:cursor+count]
            if len(group) != count:
                raise ValueError(f"missing DMA accesses after command {cmd['start']}")
            index = 0
            for offset, size in spans:
                for pos in range(0, size, 4):
                    addr = cmd["base"] + offset + pos
                    last = pos % 16 == 12 or pos+4 >= size
                    n = min(4, size-pos)
                    mask = (1 << n)-1 if writing else 0
                    value = word(expected if writing else initial, addr)
                    if writing and n < 4:
                        value &= (1 << (8*n))-1
                    status = 2 if writing and cmd["error"] and last else 0
                    verify(group[index], writing, addr, value, mask, last, status)
                    index += 1
            if not writing:
                if group[0].issued != cmd["start"]+1 or group[-1].replied != cmd["clear"]-1:
                    raise ValueError(f"sample {group[0].sample}: wrong read/clear ordering")
                cmd.update(first_read=group[0].sample, last_read_reply=group[-1].replied, reads=count)
            else:
                if group[0].issued != cmd["last_store"]+2 or group[-1].replied != cmd["response"]:
                    raise ValueError(f"sample {group[0].sample}: wrong result write/completion ordering")
                cmd.update(first_write=group[0].sample, last_write=group[-1].sample, writes=count,
                           last_mask=group[-1].mask, last_word=group[-1].word)
            cursor += count
    if cursor != len(accesses):
        raise ValueError(f"sample {accesses[cursor].sample}: extra DMA access")


def cpu_traffic(accesses, commands):
    """Allow an IRQ between a scratch read and its write. Check the complete order."""
    initial, expected = layout.initial(), layout.expected()
    loops = []
    cursor = 0
    for job in range(len(layout.JOBS)):
        start = BASE + job*layout.STRIDE
        addr = start + firmware.WORK
        original = word(initial, addr)
        attempts = [c for c in commands if c["job"] == job]
        if len(accesses) < cursor+8 or accesses[cursor].replied >= attempts[0]["start"]:
            raise ValueError(f"job {job}: missing initial scratch read")
        verify(accesses[cursor], False, addr, original)
        cursor += 1
        updates = 0
        while cursor+1 < len(accesses) and not accesses[cursor].write:
            value = (original+updates) & 0xffffffff
            verify(accesses[cursor], False, addr, value)
            verify(accesses[cursor+1], True, addr, (value+1) & 0xffffffff, 15)
            cursor += 2
            updates += 1
        if not updates or len(accesses) < cursor+5 or accesses[cursor].issued <= attempts[-1]["ack"]:
            raise ValueError(f"job {job}: missing contention or early restore")
        verify(accesses[cursor], True, addr, original, 15)
        for i, offset in enumerate((0x200, 0x4b8, 0x500, 0x5ac), 1):
            verify(accesses[cursor+i], False, start+offset, word(expected, start+offset))
        loops.append(updates)
        cursor += 5
    if len(accesses) != cursor+1:
        raise ValueError("missing or extra CPU access before exit")
    verify(accesses[-1], True, BASE, 1, 15)
    return loops


def compare(actual, label):
    expected = layout.expected()
    if len(actual) != SIZE:
        raise ValueError(f"{label}: expected {SIZE} bytes")
    for i, (got, want) in enumerate(zip(actual, expected, strict=True)):
        if got != want:
            raise ValueError(f"{label} at {BASE+i:#x}: expected {want:#04x}, got {got:#04x}")


def audit(rows, profile, final: bytes):
    if profile not in firmware.PROFILES or not rows:
        raise ValueError("unknown N4b firmware or empty trace")
    retry = profile.endswith("_retry")
    bus = Bus(layout.initial(), retry, size=SIZE)
    commands = Commands(retry)
    for n, (pins, after, before) in enumerate(rows, 1):
        check(pins, dict(rst=int(n == 1), scan=0, inject=int(retry)), n, "inputs")
        if (before is None) != (n == 1):
            raise ValueError(f"sample {n}: wrong pre-edge observation")
        commands.step(n, before, after)
        if n == 1:
            bus.view(n, _shared(after), "after")
        else:
            bus.step(n, _shared(before), _shared(after))
    bus.drain(len(rows))
    log = commands.finish()
    if not bus.collisions:
        raise ValueError("no simultaneous CPU and DMA requests")
    pins = MASTER | SLAVE

    def channels():
        for p, after, before in rows:
            yield (dict(rst=p["rst"]), {k: after["d_"+k] for k in MASTER},
                   {k: before["d_"+k] for k in pins} if before is not None else None)

    transfers = protocol.check(channels())
    cpu, dma = bus.ports
    dma_traffic([a for a in bus.accesses if a.owner == "dma"], log)
    scratch = cpu_traffic([a for a in bus.accesses if a.owner == "cpu"], log)
    compare(bus.memory, "physical replay")
    compare(final, "scan")
    return dict(collisions=bus.collisions, cpu=cpu.summary(), dma=dma.summary(),
                protocol=transfers, commands=log, scratch=scratch, memory_sha256=sha256(final).hexdigest(),
                guards=SIZE-4-len(layout.JOBS)*(700+175+4))


def faults(rows, profile, final: bytes):
    """Perturb a single observation at a time, holding every other pin fixed."""
    def first(predicate):
        return next(i for i, (_, _, b) in enumerate(rows, 1) if b and predicate(b))

    def reject(candidate, scan, name, prefix):
        try:
            audit(candidate, profile, scan)
        except ValueError as e:
            if str(e).startswith(prefix):
                return str(e)
            raise
        raise ValueError(f"undetected observation fault {name}")

    # Premature success on the final physical store must fail before B is accepted.
    tail = first(lambda p: p["wr_fire"] and p["grant_dma"] and p["wr_strb"] == 7)
    cases = {
        "task": (first(lambda p: p["start"]), "before", "base", layout.STRIDE),
        "owner": (first(lambda p: p["c_req"] and p["d_req"]), "before", "grant_dma", 1),
        "feed": (first(lambda p: p["beat_valid"] and p["beat_ready"]), "before", "a_word", 1),
        "store": (first(lambda p: p["store"]), "before", "store_sum", 1),
        "response": (first(lambda p: p["d_bvalid"] and p["d_bready"]), "before", "d_bresp", 2),
        "last_mask": (tail, "before", "wr_strb", 8),
        "early_done": (tail, "after", "done", 1),
    }
    found = {}
    for name, (n, phase, pin, change) in cases.items():
        candidate = rows.copy()
        p, after, before = rows[n-1]
        if phase == "before":
            before = before | {pin: before[pin] ^ change}
        else:
            after = after | {pin: after[pin] ^ change}
        candidate[n-1] = p, after, before
        found[name] = reject(candidate, final, name, f"sample {n} {phase}.{pin}:")
    broken = bytearray(final)
    broken[0x5af] ^= 1
    found["guard"] = reject(rows, broken, "guard", f"scan at {BASE+0x5af:#x}:")
    return found
