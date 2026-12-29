"""Independent position and packet oracles for the Gray conversion holdout."""
from itertools import product

from experiments.constant_math.hold.fixtures import Case, clock


def reflected(index):
    """Locate a position by reflecting into the lower half at every boundary."""
    code = 0
    while index:
        half = 1 << (index.bit_length() - 1)
        code += half
        index = 2 * half - 1 - index
    return code


def position(code):
    """Fold Gray digit prefixes into the binary index, from short to long."""
    index = 0
    for bit in range(code.bit_length()):
        if code & (1 << bit):
            index = (2 << bit) - 1 - index
    return index


def samples(w):
    span = 1 << w
    if w <= 5:
        yield from product(range(span), repeat=2)
    else:
        boundary = {0, 1, span - 1, span // 2, span // 2 - 1, span - 2,
                    sum(1 << i for i in range(0, w, 2))}
        yield from product(sorted(boundary), repeat=2)
        for i in range(w):
            yield 1 << i, span - 1 - (1 << i)
            yield span - 1 - (1 << i), 1 << i


def ring(w, fault=None):
    span = 1 << w
    empty = dict(issued=0, location=0, alarm=0)
    rows = []
    state = empty
    for i, (command, feedback) in enumerate(samples(w)):
        zone_lo, zone_hi = (i * 7 + 1) % span, (i * 11) % span
        data = dict(command=command, feedback=feedback, zone_lo=zone_lo, zone_hi=zone_hi)
        if i % 41 == 0:
            state = empty
            clock(rows, dict(rst=1, take=1, **data), state)
        if i % 5 == 1:
            clock(rows, dict(rst=0, take=0, **data), state)
        loc = command if fault == "source" else position(feedback)
        code = reflected((command + int(fault != "wrap")) % span)
        # Modular distance implements inclusive intervals, including the seam.
        hit = (loc - zone_lo) % span <= (zone_hi - zone_lo) % span
        state = dict(issued=code, location=loc, alarm=int(hit and (fault != "endpoint" or loc != zone_hi)))
        clock(rows, dict(rst=0, take=1, **data), state)
    return Case("ring", dict(W=w), {}, dict(rst=1, take=1, command=w, feedback=w, zone_lo=w, zone_hi=w),
                dict(issued=w, location=w, alarm=1), {}, rows)


def packet(w):
    mask = (1 << w) - 1
    rows = []
    for i, (tag, incoming) in enumerate(samples(w)):
        pins = dict(tag=tag, incoming=incoming)
        if i % 31 == 0:
            state = dict(send_code=0, read_tag=0, agrees=0)
            clock(rows, dict(rst=1, load=1, **pins), state)
        if i % 3 == 0:
            clock(rows, dict(rst=0, load=0, **pins), state)
        actual = position(incoming)
        state = dict(send_code=reflected(mask-tag), read_tag=actual, agrees=int(tag == actual))
        clock(rows, dict(rst=0, load=1, **pins), state)
        if i % 7 == 2:
            # Exercise a positive equality result even in the wide sparse suite.
            state = dict(send_code=reflected(mask-tag), read_tag=tag, agrees=1)
            clock(rows, dict(rst=0, load=1, tag=tag, incoming=reflected(tag)), state)
    return Case("packet", dict(W=w), {}, dict(rst=1, load=1, tag=w, incoming=w),
                dict(send_code=w, read_tag=w, agrees=1), {}, rows)


HOLD_WIDTHS = (1, 3, 5, 13, 65, 129)
EDIT_WIDTHS = (1, 4, 5, 11, 67)
FAULTS = ("source", "wrap", "endpoint")
