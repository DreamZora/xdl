"""Single-transaction DMA timing oracle, independent of DUT outputs and sources."""
from dataclasses import dataclass

from ...example_history import ROOT
from .. import INPUTS, OUTPUTS
from ..bytespec import BASE, SIZE, plan, valid
from ..bytespec.cases import IMAGE

# R6c checks four separate word registers and exact fault-injection sites.
SOURCES = [ROOT / "examples/dma/DmaCopy.xdl", ROOT / "examples/dma/DmaPlan.xdl"]
GRAPH = {"DmaCopy": {"plan": "DmaPlan"}, "DmaPlan": {}}
IDLE = dict.fromkeys(OUTPUTS, 0)
QUIET = dict.fromkeys(INPUTS, 0)
BUSY = dict(IDLE, busy=1)
ERROR = dict(IDLE, error=1, irq=1)
DONE = dict(IDLE, done=1, irq=1)
A, B, END = BASE + 0x100, BASE + 0x2200, BASE + SIZE


@dataclass(frozen=True)
class Delay:
    ar: int = 0
    r: int = 0
    aw: int = 0
    w: int = 0
    b: int = 0
    gap: int = 0  # wait cycles between consecutive R and consecutive W beats


@dataclass(frozen=True)
class Fault:
    signal: str
    value: int
    burst: int = 0
    beat: int = 0


def _transfer(src, dst, length, delay=Delay(), fault=None):
    """Yield (pre, inputs). Adjacent observations give each edge's two sides."""
    yield IDLE, dict(start=1, src=src, dst=dst, length=length)
    status = ERROR
    if valid(src, dst, length):
        for i, (source, target, count) in enumerate(plan(src, dst, length)):
            beats = (count+3)//4
            bad = fault if fault and fault.burst == i else None
            address = dict(BUSY, arvalid=1, araddr=source, arlen=beats-1, arsize=2, arburst=1)
            for _ in range(delay.ar):
                yield address, {}
            yield address, {"arready": 1}
            words = []
            for k in range(beats):
                offset = source-BASE+4*k
                word = int.from_bytes(IMAGE[offset:offset+4], "little")
                words.append(word)
                for _ in range(delay.gap if k else delay.r):
                    yield dict(BUSY, rready=1), {}
                response = dict(rvalid=1, rdata=word, rlast=int(k == beats-1))
                if bad and bad.signal.startswith("r") and bad.beat == k:
                    response[bad.signal] = bad.value
                yield dict(BUSY, rready=1), response
            if bad and bad.signal.startswith("r"):
                break  # drain the entire planned read, then stop before AW/W

            # AW and W advance on independent schedules, including all W before AW.
            last_w = delay.w + (beats-1)*(1+delay.gap)
            for t in range(max(delay.aw, last_w)+1):
                out, peer = BUSY.copy(), {}
                if t <= delay.aw:
                    out.update(awvalid=1, awaddr=target, awlen=beats-1, awsize=2, awburst=1)
                    peer["awready"] = int(t == delay.aw)
                if t <= last_w:
                    k = max(0, (t-delay.w+delay.gap)//(1+delay.gap))
                    mask = (1 << min(4, count-4*k))-1
                    out.update(wvalid=1, wdata=words[k], wstrb=mask, wlast=int(k == beats-1))
                    peer["wready"] = int(t == delay.w+k*(1+delay.gap))
                yield out, peer
            for _ in range(delay.b):
                yield dict(BUSY, bready=1), {}
            peer = {"bvalid": 1}
            if bad:
                peer[bad.signal] = bad.value
            yield dict(BUSY, bready=1), peer
            if bad:
                break
        else:
            status = DONE
    # The first start while an unacknowledged result exists must be ignored.
    yield status, {}
    yield status, dict(start=1, src=A, dst=B, length=4)
    yield status, {}
    yield status, dict(ack=1)


def _job(*args, cancel=None, **kwargs):
    for t, (pre, peer) in enumerate(_transfer(*args, **kwargs)):
        # Change the command while busy. Re-sampling it would produce a different copy.
        if pre["busy"] and t == 2:
            peer.update(start=1, src=B+4, dst=A, length=7)
        if pre["busy"] and t == 4:
            peer.update(ack=1)
        if cancel == t:
            yield pre, dict(peer, rst=1)
            return
        yield pre, peer
    if cancel is not None:
        raise ValueError(f"unreachable reset offset {cancel}")


def _group(*jobs):
    cycles = [(IDLE, dict(rst=1))]
    for job in jobs:
        cycles.extend(job)
    cycles.append((IDLE, {}))
    return [(QUIET | pins, post.copy(), pre.copy())
            for (pre, pins), (post, _) in zip(cycles, cycles[1:])]


def _invalid():
    yield from ((A, B, n) for n in (0, 4097, 0x10001, 0xFFFFFFFF))
    for bad in (BASE-4, END, END-4, 0xFFFFFFFC, A+1, A+2, A+3):
        yield bad, B, 9
        yield B, bad, 9
    yield A, A, 1
    yield A, A+8, 9
    yield A+8, A, 9


def _resets():
    # Sweep every edge of a two-burst copy. First burst includes two W beats
    # before the address, then two more W beats after physical writes start.
    args = (A, B, 19, Delay(ar=1, r=2, aw=3, gap=1, b=2))
    for offset, (pre, _) in enumerate(_transfer(*args)):
        if pre["irq"] and not pre["done"]:
            raise ValueError("expected a successful reset control")
        yield _job(*args, cancel=offset)
        yield _job(A+0x40, B+0x40, 3)
    # An accepted AW without W and a read fault being drained.
    yield _job(A, B, 16, Delay(w=3), cancel=7)
    yield _job(A, B, 16, fault=Fault("rresp", 2), cancel=3)
    yield _job(A, B, 16)


def cases():
    """Each group starts at reset and ends idle. The first pre-slot is padding."""
    return dict(
        basic=_group(_job(A, B, 16), _job(A+16, B+16, 1), _job(A+32, B+32, 23)),
        split_src=_group(_job(BASE+0xffc, B, 27, Delay(aw=9))),
        split_dst=_group(_job(A, BASE+0x2ff8, 31, Delay(w=7))),
        split_both=_group(_job(BASE+0xffc, BASE+0x2ff8, 27, Delay(ar=3, gap=2))),
        invalid=_group(*(_job(*cmd) for cmd in _invalid()), _job(A, B, 1)),
        tails=_group(*(_job(A+32*n, B+32*n, n) for n in range(1, 21))),
        delayed_b=_group(_job(A, B, 33, Delay(ar=17, r=9, aw=5, w=2, b=41, gap=3))),
        read_error=_group(*(_job(A, B, 43, fault=Fault("rresp", 2+k%2, 1, k))
                            for k in range(4)), _job(A, B, 43)),
        write_error=_group(_job(A, B, 41, fault=Fault("bresp", 2, 1)),
                           _job(A, B, 7, fault=Fault("bresp", 3)), _job(A, B, 41)),
        resets=_group(*_resets()),
        stress=_group(_job(END-4096, BASE, 4096), _job(END-4, BASE+4096, 4)),
    )


def malformed():
    """These defensive tests intentionally violate the peer contract."""
    return {name: _group(_job(A, B, 25, fault=fault), _job(A, B, 3))
            for name, fault in dict(rid=Fault("rid", 1), bid=Fault("bid", 1),
                                    early=Fault("rlast", 1), missing=Fault("rlast", 0, beat=3)).items()}


def rows():
    return [row for group in cases().values() for row in group]
