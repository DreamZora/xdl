"""Expected pin sequence from independent coordinates, bytes and actual handshakes."""
from functools import cache
from struct import pack

from ...n4a import layout
from ...n4a.engine.model import Engine, FINISH
from ...n4a.engine.vectors import IDLE, loads
from ...r6c import MASTER, STATUS
from ...r6c.arbiter.bus import check
from ..control import BASE
from ..dma import DEBUG

QUIET = dict.fromkeys(STATUS | DEBUG | {"d_"+k: v for k, v in MASTER.items()} | {"meip": 1}, 0)
OPERANDS = ((0x40, 189), (0x100, 135))


@cache
def compute(job):
    """Precompute one independent N3 deadline schedule per task, before reading DUT data."""
    case = layout.JOBS[job]
    engine = Engine()
    engine.step(dict(IDLE, rst=1))
    for pins in loads(case):
        engine.step(IDLE | pins)
    engine.step(dict(IDLE, clear=1))
    rows = []
    for _ in range(FINISH):
        _, _, before = engine.step(IDLE)
        rows.append({k: before[k] for k in DEBUG if k != "clear"})
    accepted = [i for i, p in enumerate(rows, 1) if p["beat_valid"] and p["beat_ready"]]
    stored = [i for i, p in enumerate(rows, 1) if p["store"]]
    if (accepted[0], len(accepted), stored[0], stored[-1], len(stored)) != (4, 486, 136, 2161, 175):
        raise ValueError("unexpected reference timing")
    return rows


def outputs(job):
    case = layout.JOBS[job]
    return ((0x200, pack("<175i", *case.sums)), (0x500, pack("<175b", *case.quantized)))


def address(channel, base, size):
    attrs = dict(valid=1, addr=base, size=2, burst=1, len=(size-1)//4)
    return {"d_"+channel+k: value for k, value in attrs.items()}


def transfer(job, first, retry):
    """Yield the next master's pins. Only READY and response VALID advance time here."""
    base = BASE + job * layout.STRIDE
    prior = dict(beat_ready=int(first))
    for start, length in OPERANDS:
        for byte in range(0, length, 16):
            size = min(length-byte, 16)
            offer = address("ar", base+start+byte, size) | prior
            while not (yield offer)["d_arready"]:
                pass
            for _ in range(0, size, 4):
                while not (yield dict(prior, d_rready=1))["d_rvalid"]:
                    pass
    yield dict(prior, clear=1)
    for edge in compute(job):
        yield edge
    yield {}  # publish after the final internal store
    for start, payload in outputs(job):
        for byte in range(0, len(payload), 16):
            block = payload[byte:byte+16]
            aw = address("aw", base+start+byte, len(block))
            for pos in range(0, len(block), 4):
                part = block[pos:pos+4]
                # The quantized path collects bytes serially while AW is independent.
                for _ in range(len(part)-1 if start == 0x500 else 0):
                    if (yield aw)["d_awready"]:
                        aw = {}
                data = dict(d_wvalid=1, d_wdata=int.from_bytes(part, "little"),
                            d_wstrb=(1 << len(part))-1, d_wlast=int(pos+4 >= len(block)))
                while True:
                    pre = yield aw | data
                    if pre["d_awready"]:
                        aw = {}
                    if pre["d_wready"]:
                        break
            while aw and not (yield aw)["d_awready"]:
                pass
            while not (yield dict(d_bready=1))["d_bvalid"]:
                pass
            if retry:
                return


class Commands:
    def __init__(self, retry):
        self.tasks = ([(0, True)] if retry else []) + [(0, False), (1, False)]
        self.log = []
        self.transfer = None
        self.expected = dict(QUIET, beat_ready=1)

    def step(self, n, before, after):
        if before is not None:
            check(before, self.expected, n, "before")
            if before["start"]:
                if self.transfer or self.expected["irq"] or len(self.log) >= len(self.tasks):
                    raise ValueError(f"sample {n}: unexpected start")
                job, retry = self.tasks[len(self.log)]
                base = BASE + job*layout.STRIDE
                check(before, dict(base=base, ack=0), n, "before")
                self.transfer = transfer(job, not self.log, retry)
                self.log.append(dict(job=job, start=n, base=base, error=int(retry)))
                self.expected = dict(QUIET | next(self.transfer), busy=1)
            elif before["ack"]:
                if not self.expected["irq"]:
                    raise ValueError(f"sample {n}: premature ack")
                self.log[-1]["ack"] = n
                self.expected = QUIET
            elif self.transfer:
                job = self.log[-1]
                if before["clear"]:
                    job["clear"] = n
                if before["store"]:
                    job["last_store"] = n
                try:
                    self.expected = dict(QUIET | self.transfer.send(before), busy=1)
                except StopIteration:
                    job["response"] = n
                    error = job["error"]
                    self.expected = dict(QUIET, done=1-error, error=error, irq=1, meip=1)
                    self.transfer = None
        check(after, self.expected, n, "after")

    def finish(self):
        if len(self.log) != len(self.tasks) or "ack" not in self.log[-1]:
            raise ValueError("missing DMA completion or software acknowledgement")
        return self.log
