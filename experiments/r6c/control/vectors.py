"""A fixed manager schedule. No DUT output determines a stimulus or deadline."""
from itertools import product

from ...axi_lite.protocol import check
from . import COMMAND, DST, IDLE, LENGTH, SRC, Control

A, B = 0x80004FFC, 0x80006FF8
DRAIN = dict(bready=1, rready=1)


def aw(addr, prot=0):
    return dict(awvalid=1, awaddr=addr, awprot=prot)


def w(value, mask=15):
    return dict(wvalid=1, wdata=value, wstrb=mask)


def ar(addr, prot=0):
    return dict(arvalid=1, araddr=addr, arprot=prot)


def directed():
    yield dict(rst=1)
    yield aw(SRC) | ar(SRC)
    yield w(A)
    # Keep the next W and AR visible until the outstanding B/R slots open.
    next_w = w(B) | ar(DST)
    yield next_w
    yield next_w | dict(bready=1)
    yield next_w | dict(rready=1)
    yield aw(DST) | ar(DST)
    yield DRAIN
    yield aw(LENGTH) | w(27) | ar(LENGTH)
    yield DRAIN
    yield aw(COMMAND) | w(1) | ar(COMMAND)
    yield {}
    yield dict(busy=1, rready=1)
    yield ar(COMMAND) | dict(busy=1)
    yield dict(bready=1, busy=1)
    yield aw(SRC) | w(9) | dict(busy=1)
    yield DRAIN | dict(done=1)
    yield aw(COMMAND) | w(1) | dict(done=1)
    yield DRAIN | dict(done=1)
    yield aw(COMMAND) | w(2) | ar(COMMAND) | dict(done=1, error=1)
    yield dict(done=1, error=1)
    yield DRAIN
    yield aw(COMMAND) | w(1)
    yield DRAIN
    yield aw(LENGTH) | w(123, 3)
    yield DRAIN
    yield aw(SRC+1) | w(3) | ar(SRC+2)
    yield DRAIN
    yield aw(COMMAND) | w(1) | dict(error=1)
    yield DRAIN | dict(error=1)
    # The state at pairing is authoritative in either order.
    yield aw(COMMAND) | dict(busy=1)
    yield w(2) | dict(error=1)
    yield DRAIN
    yield w(1)
    yield aw(COMMAND) | dict(busy=1)
    yield DRAIN
    # Make AW backpressure visible for the next transaction. The W half
    # arrives later and must not be confused with the preceding command.
    yield aw(COMMAND) | w(2)
    for _ in range(9):
        yield aw(DST)
    yield aw(DST) | dict(bready=1)
    yield aw(DST)
    for _ in range(11):
        yield {}
    yield w(0xDEADBEEF)
    yield DRAIN


def matrix():
    # Cover all masks on every register and both commands. Strip low and high
    # address bits separately with invalid accesses and vary protection bits.
    for index, (addr, mask) in enumerate(product((SRC, DST, LENGTH, COMMAND, COMMAND), range(16))):
        word = (1 if index < 64 else 2) if addr == COMMAND else 0xABCD0000 + index
        read = ar(addr, index % 8)
        address, payload = aw(addr, (index+1) % 8), w(word, mask)
        if index % 3 == 0:
            yield address
            yield payload | read
        elif index % 3 == 1:
            yield payload
            yield address | read
        else:
            yield address | payload | read
        yield DRAIN
    for addr in [SRC-4, COMMAND+4, 0x80002000, 0xFFFFFFFF, *range(SRC, COMMAND+4)]:
        yield aw(addr) | w(1) | ar(addr)
        yield DRAIN
    # Test status even in combinations that the current engine never emits.
    for status in range(8):
        flags = dict(busy=status & 1, done=status >> 1 & 1, error=status >> 2)
        for addr, value in ((SRC, 100+status), (DST, 200+status), (LENGTH, 300+status),
                            (COMMAND, 0), (COMMAND, 1), (COMMAND, 2), (COMMAND, 3),
                            (COMMAND, 0x80000001)):
            yield aw(addr) | w(value) | ar(COMMAND) | flags
            yield DRAIN


def cancellations():
    for first, second in ((aw(SRC), w(A)), (w(B), aw(DST))):
        yield first
        yield second | dict(rst=1)
        yield second
        yield first | dict(rst=1)
    yield aw(LENGTH) | w(4096) | ar(LENGTH)
    yield DRAIN | dict(rst=1)
    yield aw(COMMAND) | w(1) | ar(COMMAND)
    yield DRAIN | dict(rst=1)
    yield aw(COMMAND) | w(2) | ar(COMMAND) | dict(rst=1)
    yield aw(SRC) | w(A)
    yield DRAIN
    yield ar(SRC)
    yield DRAIN


def suite():
    device, rows, ranges = Control(), [], {}
    for block in (directed, matrix, cancellations):
        first = len(rows)+1
        rows.extend(device.step(IDLE | pins) for pins in block())
        ranges[block.__name__] = [first, len(rows)]
    report = check(rows)
    report["ranges"] = ranges
    for pin in ("start", "ack"):
        report[pin] = [n for n, (_, post, _) in enumerate(rows, 1) if post[pin]]
    return rows, report
