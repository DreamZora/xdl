"""Hand-scheduled DMA transfers, with no planner or AXI model in the oracle."""
from .. import INPUTS, OUTPUTS

SRC = 0x80004FFC
DST = 0x80006FF8
START = dict(start=1, src=SRC, dst=DST, length=27)
ZERO = dict.fromkeys(OUTPUTS, 0)
BUSY = dict(busy=1)
R = dict(busy=1, rready=1)
B = dict(busy=1, bready=1)
FAIL = dict(irq=1, error=1)
DONE = dict(irq=1, done=1)


def ar(offset, slot=0, beats=1):
    return dict(busy=1, araddr=SRC+offset, arvalid=1, arid=slot, arsize=2, arburst=1, arlen=beats-1)


def aw(offset, slot=0, beats=1):
    return dict(busy=1, awaddr=DST+offset, awvalid=1, awid=slot, awsize=2, awburst=1, awlen=beats-1)


def w(data, mask=15, last=1):
    return dict(busy=1, wvalid=1, wdata=data, wstrb=mask, wlast=last)


def vectors(ids):
    if ids not in (1, 2):
        raise ValueError("expected one or two IDs")
    other = ids - 1
    rows = []

    def edge(post, **inputs):
        previous = rows[-1][1] if rows else ZERO
        rows.append((dict.fromkeys(INPUTS, 0) | inputs, ZERO | post, previous))

    def launch():
        edge(ar(0), **START)
        edge(ar(4, other) | R, arready=1)

    edge({}, rst=1)
    edge(FAIL, start=1, src=SRC, dst=SRC, length=4)
    edge(FAIL, **START)  # No implicit acknowledgement.
    edge({}, ack=1)
    launch()
    edge(ar(4, other) | R, **START)  # Remain stalled despite another start.
    edge(R, arready=1)
    # Return slot 1 first in the two-ID case. Send both W before AW0.
    edge(R, rvalid=1, rid=other, rlast=1, rdata=22 if other else 11)
    edge(aw(0) | w(11), rvalid=1, rlast=1, rdata=11 if other else 22)
    edge(aw(0) | w(22), wready=1)
    edge(aw(0), wready=1)
    edge(aw(4, other) | B, awready=1)
    edge(B, awready=1)
    edge(B, bvalid=1, bid=other)
    edge(ar(8, beats=4), bvalid=1)

    # Batch 2 is four full words and a three-byte tail. Interleave R,
    # accept both AW before any W, and retire B0 while W1 is stalled.
    edge(ar(24, other) | R, arready=1)
    edge(R, arready=1)
    edge(R, rvalid=1, rdata=31)
    tail = 0xDE123456
    if other:
        edge(R, rvalid=1, rid=1, rdata=tail, rlast=1)
    edge(R, rvalid=1, rdata=32)
    edge(R, rvalid=1, rdata=33)
    first = aw(8, beats=4) | w(31, last=0)
    edge(first if other else R, rvalid=1, rdata=34, rlast=1)
    if not other:
        edge(first, rvalid=1, rdata=tail, rlast=1)
    edge(aw(24, other) | w(31, last=0), awready=1)
    edge(w(31, last=0), awready=1)
    edge(w(32, last=0), wready=1)
    edge(w(33, last=0), wready=1)
    edge(w(34), wready=1)
    edge(w(tail, 7) | B, wready=1)
    edge(w(tail, 7), bvalid=1)
    edge(B, wready=1)
    edge(B, ack=1)
    edge(DONE, bvalid=1, bid=other)
    edge(DONE)
    edge({}, ack=1)

    # Early R error during AR1 backpressure. Still drain slot 1, write nothing.
    launch()
    edge(ar(4, other), rvalid=1, rresp=2, rlast=1)
    edge(R, arready=1)
    edge(FAIL, rvalid=1, rid=other, rlast=1)
    edge({}, ack=1)

    # An early B error must not cancel a stalled AW1 or W1.
    launch()
    edge(R, arready=1, rvalid=1, rdata=11, rlast=1)
    edge(aw(0) | w(11), rvalid=1, rid=other, rdata=22, rlast=1)
    edge(aw(4, other) | w(22) | B, awready=1, wready=1)
    edge(aw(4, other) | w(22), bvalid=1, bresp=3)
    edge(B, awready=1, wready=1)
    edge(FAIL, bvalid=1, bid=other)
    edge({}, ack=1)

    # Reset overrides the two pending reads. The one-byte retry is a
    # single-slot batch and its final-edge B error must suppress done.
    launch()
    edge(R, arready=1)
    edge({}, rst=1, rvalid=1, rlast=1)
    edge(ar(0), start=1, src=SRC, dst=DST, length=1)
    edge(R, arready=1)
    edge(aw(0) | w(77, 1), rvalid=1, rlast=1, rdata=77)
    edge(B, awready=1, wready=1)
    edge(FAIL, bvalid=1, bresp=2)
    edge({}, ack=1)
    # Deliberately malformed target: with only slot 0 active, a reply on
    # ID 1 cannot complete it. Supply the genuine response next to drain.
    for read_fault in (True, False):
        edge(ar(0), start=1, src=SRC, dst=DST, length=4)
        edge(R, arready=1)
        if read_fault:
            edge(R, rvalid=1, rid=1, rlast=1)
            edge(FAIL, rvalid=1, rlast=1)
        else:
            edge(aw(0) | w(22), rvalid=1, rdata=22, rlast=1)
            edge(B, awready=1, wready=1)
            edge(B, bvalid=1, bid=1)
            edge(FAIL, bvalid=1)
        edge({}, ack=1)

    # 4096 bytes, fixed independent decomposition in 32-bit words:
    # two page ends, 127 full pairs, then one full and one half burst.
    edge(ar(0), start=1, src=SRC, dst=DST, length=4096)
    offset = 0
    for n0, n1 in [(1, 1)] + [(4, 4)] * 127 + [(4, 2)]:
        split = offset + 4*n0
        end = split + 4*n1
        edge(ar(split, other, n1) | R, arready=1)
        edge(R, arready=1)
        # Use the original source address as the payload of each word.
        # Keep AW0 stalled until the entire W stream has transferred.
        address = aw(offset, beats=n0)
        initial = address | w(SRC+offset, last=int(n0 == 1))
        for pos in range(offset, end, 4):
            last = int(pos+4 in (split, end))
            edge(initial if pos+4 == end else R, rvalid=1, rid=other if pos >= split else 0,
                 rdata=SRC+pos, rlast=last)
        for pos in range(offset+4, end, 4):
            edge(address | w(SRC+pos, last=int(pos+4 in (split, end))), wready=1)
        edge(address, wready=1)
        edge(aw(split, other, n1) | B, awready=1)
        edge(B, awready=1)
        edge(B, bvalid=1)
        edge(DONE if end == 4096 else ar(end, beats=4), bvalid=1, bid=other)
        offset = end
    if offset != 4096:
        raise ValueError("incomplete 4 KiB schedule")
    edge({}, ack=1)
    return rows
