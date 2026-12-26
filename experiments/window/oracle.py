"""Window expectations use the whole accepted raster, never a line buffer."""
from dataclasses import dataclass
from random import Random

from ..stage8b.storage.oracle import word


@dataclass(frozen=True)
class Case:
    width: int = 9
    height: int = 7
    bits: int = 8
    top = "Window"

    @property
    def name(self):
        return f"{self.height}x{self.width}x{self.bits}"

    @property
    def params(self):
        return dict(W=self.width, H=self.height, P=self.bits)

    @property
    def ports(self):
        return (dict(rst=1, valid_in=1, pixel=self.bits, ready_out=1),
                dict(ready_in=1, valid_out=1, left=(self.width - 1).bit_length(),
                     top_y=(self.height - 1).bit_length(), last_out=1, pixels=9*self.bits))


CASES = (Case(), Case(3, 3), Case(4, 4, 1), Case(6, 5, 10), Case(9, 7, 24))


def raster(case, values):
    """The latest accepted pixel is the bottom-right corner of a possible patch."""
    y, x = divmod(len(values) - 1, case.width)
    if min(x, y) < 2:
        return None
    packed = 0
    for row in range(y - 2, y + 1):
        for col in range(x - 2, x + 1):
            offset = (row - y + 2) * 3 + col - x + 2
            packed |= values[row * case.width + col] << (offset * case.bits)
    return dict(left=x - 2, top_y=y - 2, last_out=int(len(values) == case.width * case.height),
                pixels=packed)


def model(case, inputs):
    _, widths = case.ports
    accepted = []
    slot = held = None

    def observe(ready):
        values = dict(ready_in=int(slot is None or ready), valid_out=int(slot is not None),
                      left=0, top_y=0, last_out=0, pixels=0)
        if slot:
            values.update(slot)
        return {key: word(v, (1 << widths[key]) - 1) for key, v in values.items()}

    for i, pins in enumerate(inputs):
        ready = pins["ready_out"]
        before = observe(ready) if i else None
        if pins["rst"]:
            slot = held = None
            accepted.clear()
        else:
            if before is None:
                raise ValueError("first sample must reset the stream")
            value = pins["pixel"] if pins["valid_in"] else None
            if held is not None and held != value:
                raise ValueError(f"sample {i+1}: source changed a blocked offer")
            if ready:
                slot = None
            held = value
            if value is not None and slot is None:
                held = None
                accepted.append(value)
                slot = raster(case, accepted)
                if len(accepted) == case.width * case.height:
                    accepted.clear()
        yield dict(inputs=pins, before=before, after=observe(ready))


def stimuli(case):
    """First two complete frames have no bubbles. Then force three distinct resets."""
    count = case.width * case.height
    mask = (1 << case.bits) - 1
    first = 2 * case.width + 3

    def pin(pixel=None, ready=1, rst=0):
        return dict(rst=rst, valid_in=int(pixel is not None),
                    pixel=mask if pixel is None else pixel, ready_out=ready)

    yield pin(mask, rst=1)
    for i in range(count * 2):
        yield pin((i + 1) & mask)
    # Cancel the stalled last window with an unaccepted pixel already offered.
    yield pin(1, ready=0)
    yield pin(1, ready=0)
    yield pin(1, ready=0, rst=1)
    # Cancel a partial raster before any output is due.
    for _ in range(first - 1):
        yield pin(mask)
    yield pin(0, rst=1)
    # Cancel the first held window and discard its blocked input.
    for i in range(first):
        yield pin((count - i) & mask)
    for _ in range(3):
        yield pin(0, ready=0)
    yield pin(0, ready=0, rst=1)

    # Deterministic gaps, backpressure and a directed long frame-boundary stall.
    rng = Random(937)
    pending = False
    for frame in range(4):
        for i in range(count):
            if frame and i == 0:
                for _ in range(5):
                    yield pin(0, ready=0)
                yield pin(0)
                pending = False
                continue
            for _ in range(rng.randrange(3)):
                ready = rng.randrange(2)
                yield pin(ready=ready)
                pending &= not ready
            data = rng.getrandbits(case.bits)
            ready = rng.randrange(2)
            while pending and not ready:
                yield pin(data, ready=0)
                ready = rng.randrange(2)
            yield pin(data, ready)
            pending = i >= first - 1 and i % case.width >= 2
    yield pin(ready=0)
    yield pin()
    yield pin()


def coverage(case, rows):
    """Count actual transfers and require an ordered, gapless rectangle per frame."""
    received = delivered = end = cancelled = blocked = paused = stalled_end = 0
    index = 0
    pending = False
    for row in rows:
        b, p = row["before"], row["inputs"]
        if p["rst"]:
            cancelled += pending
            index = 0
        else:
            received += p["valid_in"] and b["ready_in"]["value"]
            blocked += p["valid_in"] and not b["ready_in"]["value"]
            paused += not p["valid_in"] and b["ready_in"]["value"]
            if pending and p["ready_out"]:
                y, x = divmod(index, case.width - 2)
                last = index == (case.width - 2) * (case.height - 2) - 1
                if (x, y, last) != tuple(b[k]["value"] for k in ("left", "top_y", "last_out")):
                    raise ValueError("non-raster delivery or misplaced last")
                delivered += 1
                end += last
                index = 0 if last else index + 1
            elif pending:
                stalled_end += b["last_out"]["value"]
                if any(b[k] != row["after"][k] for k in b if k != "ready_in"):
                    raise ValueError("window moved under backpressure")
        pending = row["after"]["valid_out"]["value"]
    if pending or index or end != 5 or min(blocked, paused, stalled_end, cancelled) <= 0:
        raise ValueError("missing a boundary, stall, reset or final drain")
    return dict(samples=len(rows), received=received, delivered=delivered, frames=end,
                cancelled=cancelled, blocked=blocked, paused=paused, stalled_end=stalled_end)
