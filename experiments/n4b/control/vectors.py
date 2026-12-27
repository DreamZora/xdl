"""Split-channel offers, explicit register semantics and independent byte queues."""
from collections import deque

from ...axi_lite.protocol import check
from ...n4a.layout import initial
from ...r6c.control.vectors import aw, ar, w, DRAIN
from ...r6c.shared.oracle import Scoreboard, address, payload
from . import BASE, INPUTS, RAM_INPUTS, SIZE

COMMAND, POINTER = 0x2000, 0x2004
SECOND = BASE + 2048
IMAGE = initial()


def program():
    yield dict(rst=1)
    yield aw(POINTER) | ar(POINTER)
    yield w(BASE)
    # Hold new W and AR through separate R and B drains.
    retry = w(SECOND) | ar(POINTER)
    yield retry
    yield retry | dict(bready=1)
    yield retry | dict(rready=1)
    yield aw(POINTER) | ar(POINTER)
    yield DRAIN
    yield aw(COMMAND) | w(1) | ar(COMMAND)
    yield {}
    yield DRAIN | dict(busy=1)
    yield aw(POINTER) | w(BASE) | ar(COMMAND) | dict(busy=1)
    yield DRAIN | dict(busy=1)
    yield aw(COMMAND) | w(2) | dict(busy=1)
    yield DRAIN | dict(error=1)
    yield aw(COMMAND) | w(1) | ar(COMMAND) | dict(error=1)
    yield DRAIN | dict(error=1)
    yield aw(POINTER) | w(BASE) | dict(error=1)
    yield DRAIN | dict(error=1)
    yield aw(COMMAND) | w(2) | ar(COMMAND) | dict(error=1)
    yield DRAIN | dict(error=1)
    yield aw(COMMAND) | w(1) | ar(POINTER)
    yield DRAIN
    yield aw(COMMAND) | dict(busy=1)
    yield w(2) | dict(done=1)
    yield DRAIN | dict(done=1)
    yield aw(COMMAND) | w(2)
    for _ in range(5):
        yield aw(POINTER)
    yield aw(POINTER) | dict(bready=1)
    yield aw(POINTER)
    yield w(BASE) | ar(POINTER)
    yield DRAIN
    # Cover the complete strobe set, both pulses, invalid addresses and all
    # status combinations, including values outside the actual DMA contract.
    for mask in range(16):
        for addr, word in ((POINTER, BASE+mask), (COMMAND, 1), (COMMAND, 2)):
            yield w(word, mask)
            yield aw(addr, mask % 8) | ar(addr) | dict(done=int(word == 2))
            yield DRAIN
    for addr in [0x80002000, 0x80002004, 0x2008, 0x200c, *range(COMMAND, POINTER+4)]:
        yield aw(addr) | w(1) | ar(addr)
        yield DRAIN
    for state in range(8):
        flags = dict(busy=state & 1, done=state >> 1 & 1, error=state >> 2)
        for addr, word in ((POINTER, SECOND), (COMMAND, 0), (COMMAND, 1),
                           (COMMAND, 2), (COMMAND, 3), (COMMAND, 0x80000001)):
            yield aw(addr) | w(word) | ar(COMMAND) | flags
            yield DRAIN
    for first, second in ((aw(POINTER), w(BASE)), (w(SECOND), aw(POINTER))):
        yield first
        yield second | dict(rst=1)
    yield aw(COMMAND) | w(1) | ar(COMMAND)
    yield DRAIN | dict(rst=1)
    yield ar(POINTER)
    yield DRAIN


class Control:
    def __init__(self):
        self.pointer = 0
        self.addr = self.data = self.b = self.r = self.pulse = None

    def observe(self):
        word, resp = self.r or (0, 0)
        return dict(awready=int(self.addr is None and self.b is None),
                    wready=int(self.data is None and self.b is None),
                    arready=int(self.r is None), rvalid=int(self.r is not None), rdata=word, rresp=resp,
                    bvalid=int(self.b is not None), bresp=self.b or 0, base=self.pointer,
                    start=int(self.pulse == "start"), ack=int(self.pulse == "ack"))

    def step(self, p):
        old = self.observe()
        self.pulse = None
        if p["rst"]:
            self.pointer, self.addr, self.data, self.b, self.r = 0, None, None, None, None
        else:
            status = p["busy"] + 2*p["done"] + 4*p["error"]
            if p["bready"]:
                self.b = None
            if p["rready"]:
                self.r = None
            if p["arvalid"] and old["arready"]:
                self.r = {POINTER: (self.pointer, 0), COMMAND: (status, 0)}.get(p["araddr"], (0, 2))
            if p["awvalid"] and old["awready"]:
                self.addr = p["awaddr"]
            if p["wvalid"] and old["wready"]:
                self.data = p["wdata"], p["wstrb"]
            if self.addr is not None and self.data is not None:
                word, mask = self.data
                action = None
                if mask == 15:
                    if self.addr == POINTER and not status:
                        self.pointer, action = word, "configured"
                    elif self.addr == COMMAND:
                        action = {(1, 0): "start", (2, 2): "ack", (2, 4): "ack", (2, 6): "ack"}.get((word, status))
                self.b, self.pulse = (2 if action is None else 0), action
                self.addr = self.data = None
        return p, self.observe(), old


def control():
    device = Control()
    rows = [device.step(dict.fromkeys(INPUTS, 0) | p) for p in program()]
    report = check(rows)
    for name in ("start", "ack"):
        report[name] = [n for n, (_, a, _) in enumerate(rows, 1) if a[name]]
    return rows, report


class Page(Scoreboard):
    """Keep R6c's ordering model and qualify newly accepted addresses for 4 KiB."""
    def __init__(self):
        super().__init__()
        self.memory = bytearray(IMAGE)

    def step(self, pins):
        p, _, pre = super().step(pins)
        if not p["rst"]:
            for owner, slots in self.queues.items():
                for channel in ("aw", "ar"):
                    key = owner+"_"+channel
                    if p[key+"valid"] and pre[key+"ready"]:
                        offset = p[key+"addr"] - BASE
                        count = 1+p.get(key+"len", 0)
                        slots[channel].error = not (
                            0 <= offset <= SIZE-4*count and offset % 4 == 0
                            and count <= 4 and p.get(key+"size", 2) == 2
                            and p.get(key+"burst", 1) == 1)
        return p, self.observe(p), pre


def memory():
    board = Page()

    def edge(*channels, **controls):
        p = dict.fromkeys(RAM_INPUTS, 0)
        for beat in channels:
            p.update(beat)
        return board.step(p | controls)

    def drain(schedule, inject=0):
        queues = {k: deque(v) for k, v in schedule.items()}
        for n in range(400):
            offers = [q[0][1] for q in queues.values() if q and q[0][0] <= n]
            row = edge(*offers, c_rready=int(n % 4 == 0), c_bready=int(n % 5 == 1),
                       d_rready=int(n % 5 == 2), d_bready=int(n % 7 == 4), inject=inject)
            yield row
            for channel, q in queues.items():
                if q and q[0][0] <= n and row[2][channel+"ready"]:
                    q.popleft()
            if not any(queues.values()) and not any(board.queues.values()):
                return
        raise ValueError("unconsumed requests")

    yield edge(rst=1)
    # Both reads precede the two disjoint byte writes at the last word.
    yield edge(address("c_aw", 4092), payload("c", 0x12345678, 5), address("c_ar", 4092),
               address("d_aw", 4092, tag=1), payload("d", 0xdeadbeef, 10), address("d_ar", 4092, tag=1))
    for _ in range(7):
        yield edge()
    yield edge(c_rready=1, d_rready=1, c_bready=1, d_bready=1)
    yield from drain({
        "c_ar": [(i, address("c_ar", x)) for i, x in enumerate((4092, 0, 1024, 2048, 3072, 4096, -4, 5))],
        "c_aw": [(i, address("c_aw", x)) for i, x in enumerate((1024, 2048, 3072, 4096, 0, 4092))],
        "c_w": [(3+i, payload("c", 0x20304050+i, m)) for i, m in enumerate((0, 1, 3, 7, 15, 15))],
        "d_aw": [(4, address("d_aw", 4080, 4, 1)), (6, address("d_aw", 2044, 2))],
        "d_w": [(0, payload("d", 0xabcdef00+i, 15, int(i in (3, 5)))) for i in range(6)],
        "d_ar": [(0, address("d_ar", 4080, 4, 1)), (2, address("d_ar", 2044, 2))],
    }, inject=1)
    # Crossing bursts must not touch the in-window prefix. A later legal access recovers.
    yield from drain({
        "d_aw": [(0, address("d_aw", 4088, 3)), (0, address("d_aw", 4092, tag=1))],
        "d_w": [(0, payload("d", i+1, 7, int(i >= 2))) for i in range(4)],
        "d_ar": [(0, address("d_ar", 4092, 2, 1)), (0, address("d_ar", 4088, 2))],
    })
    # Keep one committed beat, discard the stalled read and pending second beat.
    yield edge(address("c_ar", 4092), address("d_aw", 3072, 2), payload("d", 0x87654321, last=0))
    yield edge()
    yield edge()
    yield edge(payload("d", 0xdeadbeef))
    yield edge(rst=1)
    yield from drain({"d_aw": [(0, address("d_aw", 4080))], "d_w": [(2, payload("d", 0x76543210))],
                      "d_ar": [(0, address("d_ar", 3072, 2))]}, inject=1)
    for i in range(SIZE//4):
        yield edge(rst=1, scan=1, scan_addr=i)
