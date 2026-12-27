"""An independent, whole-image oracle for the three fixed firmware workloads."""
from struct import unpack_from, pack_into

from .. import firmware as fw
from ..shared import BASE, SIZE
from .bus import check


def word(image, address):
    return unpack_from("<I", image, address-BASE)[0]


def verify(a, write, address, value, mask=0, last=True, status=0):
    expected = (write, address, value, mask, last, status)
    got = (a.write, a.address, a.word, a.mask, a.last, a.status)
    if got != expected:
        raise ValueError(f"sample {a.sample} {a.owner} physical: expected {expected}, got {got}")


def dma_traffic(events, retry, source):
    """Each firmware group consumes four reads, four stores and one B."""
    groups = 16 + retry
    if len(events) != groups*8:
        raise ValueError(f"expected {groups*8} DMA accesses, got {len(events)}")
    commands = []
    released = 0
    for i in range(groups):
        group = events[8*i:8*i+8]
        offset = 16*max(0, i-retry)
        if i in (0, retry):
            commands.append(dict(issued=group[0].issued))
        failed = bool(retry and not i)
        for j in range(4):
            addr = offset+4*j
            data = word(source, fw.SRC+addr)
            read, write = group[j], group[4+j]
            verify(read, False, fw.SRC+addr, data, last=j == 3)
            mask = 1 if addr == 252 else 15
            verify(write, True, fw.DST+addr, data, mask, j == 3, 2 if failed and j == 3 else 0)
            if read.issued <= released or write.issued <= group[3].replied:
                raise ValueError(f"sample {group[0].sample} DMA issued before prior reply")
        released = group[-1].replied
        if failed or i+1 == groups:
            commands[-1].update(response=released, error=int(failed))
    return commands


def control(rows, commands):
    """Check status on both sides of each edge against the actual last B handshake."""
    idle = dict(busy=0, error=0, done=0, irq=0)
    status, active, acknowledged = idle, None, 0
    for n, (_, post, pre) in enumerate(rows, 1):
        if n > 1:
            check(pre, status, n, "before")
            if pre["start"]:
                check(pre, dict(ack=0, src=fw.SRC, dst=fw.DST, length=fw.LENGTH), n, "before")
                if active or acknowledged == len(commands):
                    raise ValueError(f"sample {n}: unexpected DMA start")
                active = commands[acknowledged]
                if active["issued"] != n+1:
                    raise ValueError(f"sample {n}: first DMA offer at {active['issued']}")
                active["start"] = n
                status = dict(idle, busy=1)
            elif pre["ack"]:
                if not status["irq"]:
                    raise ValueError(f"sample {n}: unexpected DMA ack")
                active["ack"] = n
                acknowledged += 1
                status, active = idle, None
            elif active and n == active["response"]:
                error = active["error"]
                status = dict(idle, irq=1, error=error, done=1-error)
        check(post, status, n, "after")
    if acknowledged != len(commands):
        raise ValueError(f"expected {len(commands)} acknowledged DMA commands, got {acknowledged}")


def cpu_traffic(events, profile, copied, done):
    """Only scratch may be accessed concurrently. The firmware audits 64 pairs."""
    extra = len(events)-135
    if extra < 0 or extra % 2 or bool(extra) != (profile == "race"):
        raise ValueError(f"unexpected CPU RAM access count {len(events)} for {profile}")
    for i in range(extra//2):
        verify(events[2*i], False, fw.SCRATCH, i)
        verify(events[2*i+1], True, fw.SCRATCH, i+1, 15)
    pack_into("<I", copied, fw.SCRATCH-BASE, extra//2)
    reads = [a+offset for offset in range(0, 256, 4) for a in (fw.SRC, fw.DST)]
    reads.extend(BASE+k for k in (0x3c, 0x140, 0x1fc, 0x300))
    if events[extra].issued <= done:
        raise ValueError(f"sample {events[extra].issued}: CPU audited before DMA completion")
    for event, addr in zip(events[extra:-3], reads, strict=True):
        verify(event, False, addr, word(copied, addr))
    retry = int(profile == "retry")
    for event, addr, value in zip(events[-3:], (fw.IRQ_COUNT, fw.ERROR_COUNT, fw.EXIT),
                                 (1+retry, retry, 1), strict=True):
        verify(event, True, addr, value, 15)
        pack_into("<I", copied, addr-BASE, value)
    return extra//2


def compare(image, expected, name):
    if len(image) != SIZE:
        raise ValueError(f"{name}: expected {SIZE} bytes, got {len(image)}")
    for i, (got, want) in enumerate(zip(image, expected, strict=True)):
        if got != want:
            raise ValueError(f"{name} at {BASE+i:#x}: expected {want:#04x}, got {got:#04x}")
