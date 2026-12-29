"""Inputs and independent slot model fixed before opening the two edit arms."""

from itertools import product
from random import Random

CASES = ((1, 1), (1, 3), (1, 65), (3, 8), (5, 65))


def inputs(depth, width):
    def row(data=0, valid=0, ready=0, stop=0, flush=0, rst=0):
        return dict(src_data=data, src_valid=valid, dst_ready=ready, stop=stop,
                    flush=flush, rst=rst)

    yield row(rst=1)
    if depth == 1 and width <= 3:
        words = range(1 << width)
        for old, new, controls in product([None, *words], words, product(range(2), repeat=5)):
            yield row(rst=1)
            yield row(old or 0, int(old is not None))
            yield row(new, *controls)
        return

    largest = (1 << width) - 1
    for data in [largest, 0, largest, largest, 1, 1, 1, largest >> 1, 1 << (width - 1)] * depth:
        yield row(data, 1, 1)
    for i in range(depth):
        for step in range(depth + 1):
            yield row(i + step + 1, 1, 1, 1 << i if step == 0 else 0)
    yield row(largest, 1, 1, flush=1)
    rng = Random(960017 + depth)
    for i in range(1024):
        yield row(rng.getrandbits(width), int(i % 7 != 2), rng.randrange(2),
                  rng.randrange(1 << depth) if i % 3 else 0, int(i % 73 == 10),
                  int(i % 137 == 10))
    for _ in range(depth + 1):
        yield row(ready=1)


def visible(slots, pins):
    # Start at the sink. A full slot needs its own transfer to make room.
    ready = [False] * len(slots) + [bool(pins["dst_ready"])]
    for i in reversed(range(len(slots))):
        blocked = pins["flush"] or (pins["stop"] >> i) & 1
        ready[i] = not blocked and (slots[i] is None or ready[i + 1])
    return ready, dict(src_ready=int(ready[0]), dst_data=slots[-1] or 0,
                       dst_valid=int(slots[-1] is not None and not pins["flush"]))


def vectors(depth, width, *, edited=True):
    slots = [None] * depth
    for i, pins in enumerate(inputs(depth, width)):
        ready, before = visible(slots, pins)
        if pins["rst"] or pins["flush"]:
            slots = [None] * depth
        else:
            old = slots.copy()
            previous = [pins["src_data"] if pins["src_valid"] else None] + old
            for j, value in enumerate(old):
                take = ready[j] and previous[j] is not None
                send = ready[j + 1] and value is not None
                if send:
                    slots[j] = None
                if take:
                    slots[j] = abs(previous[j] - value) if edited and send else previous[j]
        _, after = visible(slots, pins)
        yield dict(inputs=pins, expect=after, **({"before": before} if i else {}))
    assert slots == [None] * depth or width <= 3
