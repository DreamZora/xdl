"""Single-slot DmaCopy checks on both sides of every edge, independent of the target."""
from collections import deque

from .. import OUTPUTS, bytespec
from . import _pin, check as channels

_IDLE = dict.fromkeys(OUTPUTS, 0)


class _Task:
    def __init__(self):
        self.result = None
        self.phase = None
        self.segments = deque()

    def _begin(self):
        self.phase = "address"
        self.src, self.dst, count = self.segments.popleft()
        self.beats = (count+3)//4
        self.tail = (1 << ((count-1) % 4 + 1))-1
        self.words = []
        self.bad = False
        self.sent = 0
        self.addressed = False

    def expect(self, actual, n, side):
        expected = _IDLE.copy()
        if self.result:
            expected.update(irq=1)
            expected[self.result] = 1
        elif self.phase:
            expected.update(busy=1)
            if self.phase == "address":
                expected.update(arvalid=1, araddr=self.src, arlen=self.beats-1, arsize=2, arburst=1)
            elif self.phase == "read":
                expected.update(rready=1)
            else:
                if not self.addressed:
                    expected.update(awvalid=1, awaddr=self.dst, awlen=self.beats-1, awsize=2, awburst=1)
                if self.sent < self.beats:
                    last = self.sent == self.beats-1
                    expected.update(wvalid=1, wdata=self.words[self.sent], wlast=int(last),
                                    wstrb=self.tail if last else 15)
                elif self.addressed:
                    expected.update(bready=1)
        for key, value in expected.items():
            got = actual.get(key)
            if not isinstance(got, int) or got != value:
                raise ValueError(f"sample {n} {side} {key}: expected {value}, got {got}")

    def advance(self, pins, n, counts):
        if self.result:
            if _pin(pins, "ack", n):
                counts["acks"] += 1
                self.result = None
        elif not self.phase:
            if _pin(pins, "start", n):
                args = tuple(_pin(pins, key, n, 32) for key in ("src", "dst", "length"))
                counts["starts"] += 1
                if not bytespec.valid(*args):
                    self.result = "error"
                    counts["invalid"] += 1
                else:
                    self.segments = deque(bytespec.plan(*args))
                    self._begin()
        elif self.phase == "address":
            if _pin(pins, "arready", n):
                self.phase = "read"
        elif self.phase == "read":
            if _pin(pins, "rvalid", n):
                self.words.append(_pin(pins, "rdata", n, 32))
                self.bad |= _pin(pins, "rresp", n, 2) != 0
                if len(self.words) == self.beats:
                    if self.bad:
                        self.phase = None
                        self.result = "error"
                        counts["read_errors"] += 1
                    else:
                        self.phase = "write"
        elif pins["bready"]:
            if _pin(pins, "bvalid", n):
                if _pin(pins, "bresp", n, 2):
                    self.phase = None
                    self.result = "error"
                    counts["write_errors"] += 1
                elif self.segments:
                    self._begin()
                else:
                    self.phase = None
                    self.result = "done"
                    counts["done"] += 1
        else:
            self.addressed |= bool(_pin(pins, "awready", n))
            if self.sent < self.beats and _pin(pins, "wready", n):
                self.sent += 1


def _audit(rows, counts):
    task = _Task()
    for n, row in enumerate(rows, 1):
        inputs, post, pre = row
        yield row  # Reject malformed channels before interpreting their effects.
        if _pin(inputs, "rst", n):
            counts["cancelled"] += int(task.phase is not None)
            task = _Task()
        else:
            task.expect(pre, n, "before")
            task.advance(inputs | pre, n, counts)
        task.expect(post, n, "after")
    if task.phase:
        raise ValueError(f"sample {n}: unfinished task in {task.phase}")


def check(rows):
    """Require a final completion, error or reset. An unacknowledged result is allowed."""
    counts = dict(starts=0, done=0, invalid=0, read_errors=0, write_errors=0, cancelled=0, acks=0)
    report = channels(_audit(rows, counts))
    return dict(protocol=report, **counts)
