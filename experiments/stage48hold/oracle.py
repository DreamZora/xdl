"""Per-pixel expected values, including every presented and stalled line."""
import random

GROUPS = (1, 5, 8, 23)
FAULTS = {"left": 2, "blank": 3, "extend": 4, "phase": 5, "polarity": 6, "stall": 7, "count": 11}


def line(width, pins):
    # Pixel 0 is the rightmost. Sample by position, not by shifting an operand.
    source = f"{pins['dots']:0{width}b}"[::-1]
    phase = f"{pins['phase']:03b}"[::-1]
    values = []
    for x in range(width):
        index = x + pins["offset"] if pins["right"] else x - pins["offset"]
        if 0 <= index < width:
            pixel = source[index]
        elif index >= width and pins["extend"]:
            pixel = source[-1]
        else:
            pixel = "0"
        active = pixel == "1" and phase[x % 3] == "1"
        values.append(str(int(active != bool(pins["polarity"]))))
    return int("".join(reversed(values)), 2)


def rows(groups):
    w = groups * 3
    full = 2**w - 1
    hi = 2**(w-1)
    power = 2**w.bit_length()
    n = 0
    item = None

    def beat(dots=0, offset=0, right=0, extend=0, phase=7, polarity=0,
             offer=1, take=1, rst=0, cancel=0):
        nonlocal n, item
        pins = dict(dots=dots, offset=offset, right=right, extend=extend, phase=phase,
                    polarity=polarity, offer=offer, take=take, rst=rst, cancel=cancel)

        def observe():
            if rst or cancel:
                return dict(available=0, present=0, pins=0)
            return dict(available=int(item is None or take), present=int(item is not None),
                        pins=item if item is not None else 0)

        before = observe()
        if rst or cancel:
            item = None
        elif before["available"]:
            item = line(w, pins) if offer else None
        n += 1
        return dict(inputs=pins, before=before, expect=observe())

    yield beat(rst=1)
    yield beat(1, 1)
    yield beat(hi, 1, 1)
    yield beat(hi, w, 1, 1)
    yield beat(full, phase=3)
    yield beat(polarity=1)
    yield beat(take=0)
    yield beat()
    yield beat(cancel=1)
    yield beat(rst=1)
    yield beat(1, power)
    for k in range(2*power):
        for right, extend in ((0, 0), (1, 0), (1, 1)):
            for data in (0, 1, hi, full):
                yield beat(data, k, right, extend)
    for phase in range(8):
        for polarity in (0, 1):
            yield beat(full, phase=phase, polarity=polarity)
    rng = random.Random(84917 + groups)
    pending = None
    for _ in range(256):
        if pending is None:
            pending = dict(dots=rng.randrange(full+1), offset=rng.randrange(2*power),
                           right=rng.randrange(2), extend=rng.randrange(2), phase=rng.randrange(8),
                           polarity=rng.randrange(2), offer=rng.randrange(5) != 0)
            pending["offer"] = int(pending["offer"])
        row = beat(**pending, take=rng.randrange(2), cancel=int(rng.randrange(19) == 0),
                   rst=int(rng.randrange(31) == 0))
        yield row
        if not pending["offer"] or row["before"]["available"] or any(
                row["inputs"][k] for k in ("rst", "cancel")):
            pending = None
    if pending:
        yield beat(**pending)
    yield beat(offer=0)
    yield beat(offer=0)
    assert item is None
