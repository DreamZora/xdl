"""Schedule wire intervals from input handshakes, without looking at the DUT."""
from collections import deque
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from ..stage5.runner import edit

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
TOP = EXAMPLES / "uart" / "UartTx.xum"
FIFO = EXAMPLES / "fifo2" / "next.xum"
DIVISORS = (3, 8)
DIGEST = "93d9403400f1f298d735eded371054140d72e542c129244c41efe626c1c20a1c"
WORDS = (0x00, 0xff, 0x55, 0xa3)
# All byte values once, in a non-monotonic order.
BURST = tuple((i * 73 + 17) % 256 for i in range(256))
LABELS = ("start", *(f"data[{i}]" for i in range(8)), "stop")


@dataclass(frozen=True)
class Snapshot:
    name: str
    source: str
    div: int
    fault: bool = False


def shorten(source):
    return edit(source, "(symbol == STOP) & tick", "(symbol == STOP) & (phase == DIV - 2)")


def snapshots():
    from . import frozen

    base = frozen.TOP.read_text()
    comment = "// UART TX, 8N1.\n" + base
    return (Snapshot("base", base, 3), Snapshot("unchanged", base, 3),
            Snapshot("divider", base, 8), Snapshot("comment", comment, 8),
            Snapshot("fault", shorten(comment), 8, True), Snapshot("repair", comment, 8))


@dataclass
class Case:
    name: str
    div: int
    inputs: list
    expected: list  # before ready/tx, after ready/tx
    frames: list  # (1-based first sample, byte), including aborted transmissions
    counts: dict

    def location(self, sample):
        for i, (start, _) in reversed(list(enumerate(self.frames, 1))):
            if start <= sample:
                if any(item["rst"] for item in self.inputs[start - 1:sample]):
                    return "reset/idle"
                bit, offset = divmod(sample - start, self.div)
                if bit < 10:
                    return f"frame={i} bit={LABELS[bit]} tick={offset + 1}/{self.div}"
                break
        return "idle"

    def verify(self, rows):
        if len(rows) != len(self.expected):
            raise ValueError(f"{self.name} DIV={self.div}: expected {len(self.expected)} "
                             f"samples, got {len(rows)}")
        for sample, (got, want) in enumerate(zip(rows, self.expected), 1):
            if len(got) != 4:
                raise ValueError(f"sample {sample}: malformed observation {got}")
            for index, (x, y) in enumerate(zip(got, want)):
                if type(x) is not type(y) or x != y:
                    phase = "before" if index < 2 else "after"
                    pin = ("ready_in", "tx")[index % 2]
                    where = self.location(sample - (phase == "before"))
                    raise ValueError(f"DIV={self.div} sample={sample} {where} {phase} "
                                     f"{pin} expected={y} actual={x} inputs={self.inputs[sample-1]}")


def schedule(name, div):
    """Predict queue capacity and line state using absolute sample numbers.

    One registered FIFO stage precedes the line. Enqueued words reserve the
    earliest available frame starting no earlier than the following edge.
    Reset cancels all reservations, including the frame on the wire.
    """
    if div < 1:
        raise ValueError("DIV must be positive")
    words = deque(dict(frames=WORDS, burst=BURST, reset=(0x13, 0x42, 0xb9, 0xde),
                       fault=WORDS[:2], first=WORDS[:2])[name])
    case = Case(name, div, [], [], [], dict(accepted=0, stalled=0, simultaneous=0,
                                          full_exchange=0, cancelled=0, complete=0))
    counts = case.counts
    queued = deque()
    available = 0
    ready = tx = None
    current = None
    reset_at = 3 + 4 * div + 1 if name == "reset" else None
    for t in range(1, 3000 * div + 100):
        rst = t == 1 or t == reset_at
        offer = t > 1 and bool(words)
        case.inputs.append(dict(rst=int(rst), valid_in=int(offer),
                                data_in=words[0] if offer else 0))
        before = ready, tx
        if rst:
            if t == reset_at:
                counts["cancelled"] = len(queued) + int(current is not None)
                words = deque((0x5a, 0xc7))
            current = None
            queued.clear()
            available = t
        else:
            launch = bool(queued and queued[0][0] == t)
            if offer and ready:
                counts["accepted"] += 1
                counts["simultaneous"] += int(launch)
                counts["full_exchange"] += int(launch and len(queued) == 2)
                start = max(available, t + 1)
                queued.append((start, words.popleft()))
                available = start + 10 * div
            elif offer:
                counts["stalled"] += 1
            if launch:
                current = queued.popleft()
                case.frames.append(current)
        # An input can use a slot being retired on the same rising edge.
        ready = int(len(queued) < 2 or queued[0][0] == t + 1)
        tx = 1
        if current:
            start, byte = current
            bit = (t - start) // div
            tx = (0, *((byte >> i) & 1 for i in range(8)), 1)[bit]
            if t == start + 10 * div - 1:
                counts["complete"] += 1
                current = None
        case.expected.append((*before, ready, tx))
        if name == "first" and t == 3 + 10 * div:
            return case  # Includes the next start to prove the full stop duration.
        if not words and not queued and t >= available + 2:
            return case
    raise ValueError(f"schedule did not drain: {name} DIV={div}")


def fingerprint():
    digest = sha256()
    for div in DIVISORS:
        for name in ("frames", "burst", "reset", "fault", "first"):
            case = schedule(name, div)
            for data in (name, div, case.inputs, case.expected, case.frames, case.counts):
                digest.update(json.dumps(data, sort_keys=True, separators=(",", ":")).encode())
                digest.update(b"\n")
    return digest.hexdigest()
