"""Independent AHB-Lite master timeline and byte-addressed target scoreboard."""
from dataclasses import dataclass

INPUTS = dict(rst=1, htrans=2, hsize=3, haddr=32, hwrite=1, hwdata=32, hprot=4,
              hburst=3, hmastlock=1)
OUTPUTS = dict(hready=1, hresp=1, hrdata=32, image0=32, image1=32, writes0=8, writes1=8)
SOURCES = ("examples/ahb/AhbPair.xdl", "examples/ahb/AhbWord.xdl")
GRAPH = {"AhbPair": {"left": "AhbWord", "right": "AhbWord"}, "AhbWord": {}}
A, B = 0x1000, 0x1004
# Window -> (target, number of ordinary wait cycles, permission).
MAP = {A: (0, 0, True), B: (1, 0, True),
       A+8: (0, 0, False), B+8: (1, 0, False),
       A+16: (0, 2, True), B+16: (1, 2, True),
       A+24: (0, 2, False), B+24: (1, 2, False)}


@dataclass(frozen=True)
class Access:
    address: int
    size: int = 2
    data: int | None = None  # Raw HWDATA, including inactive lanes; None means read.
    fetch: bool = False

    def __post_init__(self):
        if self.size not in (0, 1, 2) or self.address % (1 << self.size):
            raise ValueError("expected a naturally aligned byte, halfword or word")
        if self.fetch and (self.size != 2 or self.data is not None):
            raise ValueError("instruction fetch must be a word read")

    @property
    def route(self):
        return MAP.get(self.address & ~3, (None, 0, False))


@dataclass(frozen=True)
class Slot:
    request: Access | None = None
    owner: Access | None = None
    response: str = "idle"
    reset: bool = False

    def pins(self):
        req = self.request
        return dict(rst=int(self.reset), htrans=2 if req else 0, hsize=req.size if req else 0,
                    haddr=req.address if req else 0, hwrite=int(bool(req and req.data is not None)),
                    hwdata=self.owner.data if self.owner and self.owner.data is not None else 0,
                    hprot=2 if req and req.fetch else 3, hburst=0, hmastlock=0)


def overlap(*operations):
    """Plan the address phase in advance. No signal from the DUT controls the plan."""
    yield Slot(operations[0])
    for i, op in enumerate(operations):
        offered = operations[i+1] if i+1 < len(operations) else None
        _, waits, allowed = op.route
        for _ in range(waits):
            yield Slot(offered, op, "wait")
        if allowed:
            yield Slot(offered, op, "okay")
        else:
            # Cancel the speculative address, drive IDLE during ERROR completion,
            # then retry the unaccepted transfer.
            yield Slot(offered, op, "error_first")
            yield Slot(None, op, "error_last")
            if offered:
                yield Slot(offered)


def schedule():
    yield Slot(reset=True)
    yield from overlap(
        Access(A, data=0x11223344), Access(B, data=0x55667788),
        Access(A, fetch=True), Access(B, fetch=True), Access(A, fetch=True),
        Access(B+16, data=0x99aabbcc), Access(A), Access(B),
        Access(A+8, data=0x12345678), Access(B, data=0xa5a5a5a5), Access(A),
        Access(B+24), Access(A+16), Access(B),
        Access(0x80001000), Access(0x80001004, data=0xdeadbeef), Access(B),
    )
    for size in (0, 1, 2):
        for lane in range(0, 4, 1 << size):
            for start, other in ((A, B), (B, A)):
                data = 0xf1e2d3c4 ^ (start << 16) ^ (lane * 0x11111111)
                yield from overlap(Access(start+16+lane, size, data), Access(other+lane, size),
                                   Access(start+lane, size), Access(other+lane, size, ~data & 0xffffffff),
                                   Access(other+16+lane, size), Access(start+lane, size))
    # Reset in each of a zero-wait write, a stalled write and a two-beat ERROR.
    for address, stop in ((A, 1), (B+16, 2), (A+8, 2)):
        sequence = list(overlap(Access(address, data=0x56789abc), Access(B, data=1)))
        yield from sequence[:stop]
        cancelled = sequence[stop]
        yield Slot(None, cancelled.owner, cancelled.response, reset=True)
        yield from overlap(Access(A), Access(B), Access(B, data=0x87654321), Access(B))
    yield Slot()


def rows():
    """Finish the prior write using its byte interval, then inspect the next data slot."""
    slots = list(schedule())
    images = [bytearray(4), bytearray(4)]
    writes = [0, 0]

    def observe(slot, reset=False):
        ready, error = dict(idle=(1, 0), wait=(0, 0), okay=(1, 0),
                            error_first=(0, 1), error_last=(1, 1))[slot.response]
        a, b = [int.from_bytes(buf, "little") for buf in images]
        data = 0
        if reset:
            ready, error = 1, 0
        elif slot.response == "okay" and slot.owner.data is None:
            data = (a, b)[slot.owner.route[0]]
        return dict(hready=ready, hresp=error, hrdata=data, image0=a, image1=b,
                    writes0=writes[0], writes1=writes[1])

    for i, slot in enumerate(slots):
        before = observe(slot, slot.reset)
        op = slot.owner
        if slot.reset:
            images = [bytearray(4), bytearray(4)]
            writes = [0, 0]
        elif slot.response == "okay" and op.data is not None:
            target = op.route[0]
            start = op.address % 4
            lane = slice(start, start+(1 << op.size))
            images[target][lane] = op.data.to_bytes(4, "little")[lane]
            writes[target] += 1
        following = Slot() if slot.reset or i+1 == len(slots) else slots[i+1]
        yield slot.pins(), observe(following), before


VECTORS = "387c572a03be9ca6e3e5ceb5e9127d8504ebd1695d0892030526c7b7fe3c6bfe"
# One-based first visible differences, frozen with the stimulus before the design.
FIRST = {
    "early_data": (3, "after", "image0", 0x11223344, 0),
    "new_target": (5, "before", "hrdata", 0x11223344, 0x55667788),
    "advance_wait": (8, "after", "hready", 0, 1),
    "short_error": (12, "after", "hready", 0, 1),
    "commit_error": (14, "after", "image0", 0x11223344, 0x12345678),
    "widen_byte": (37, "after", "image0", 0x112233c4, 0xe1e2d3c4),
    "stall_reset": (197, "before", "hready", 1, 0),
}
