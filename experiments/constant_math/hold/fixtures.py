"""Independent measurements in physical units and byte allocations per beat."""

from collections import Counter
from dataclasses import dataclass
from itertools import product


@dataclass
class Case:
    top: str
    params: dict
    explicit: dict
    inputs: dict
    outputs: dict
    registers: dict
    rows: list


def clock(rows, inputs, expected):
    row = dict(inputs=inputs, expect=expected)
    if rows:
        row["before"] = rows[-1]["expect"]
    rows.append(row)


def classify(span, intervals, low, high):
    width = intervals.bit_length()
    rows = []
    # Derive the explicit caller's indices from a scan of representable codes.
    codes = range(intervals + 1)
    first = min(n for n in codes if n * span >= low * intervals)
    past = sum(n * span <= high * intervals for n in codes)
    state = dict(value=0, inside_band=0)
    for a, b, side in product(range(1 << width), range(1 << width), range(2)):
        frame = a | (b << width)
        if frame % 31 == 0 and not side:
            state = dict(value=0, inside_band=0)
            clock(rows, dict(rst=1, take=1, second=1, readings=frame), state)
        value = (a, b)[side]
        hit = low * intervals <= value * span <= high * intervals
        state = dict(value=value, inside_band=int(hit))
        clock(rows, dict(rst=0, take=1, second=side, readings=frame), state)
        if frame % 7 == 0:
            clock(rows, dict(rst=0, take=0, second=1-side, readings=frame), state)
    return Case("classify", dict(SPAN=span, INTERVALS=intervals, LOW=low, HIGH=high),
                dict(FIRST=first, PAST=past), dict(rst=1, take=1, second=1, readings=2*width),
                dict(value=width, inside_band=1), dict(sample_q=width, pass_q=1), rows)


def fragment(bits, length):
    # Allocate bytes by offset rather than using the circuit's two quotient formulas.
    occupied = Counter(i * 8 // bits for i in range(length))
    whole = sum(count * 8 == bits for count in occupied.values())
    total = len(occupied)
    width = total.bit_length()
    rows = []
    for beat in range(1 << width):
        hit = dict(complete=int(occupied[beat] * 8 == bits), tail=int(beat == max(occupied)))
        empty = dict(complete=0, tail=0)
        clock(rows, dict(rst=1, take=1, beat=beat), empty)
        clock(rows, dict(rst=0, take=1, beat=beat), hit)
        clock(rows, dict(rst=0, take=0, beat=total), hit)
        clock(rows, dict(rst=0, take=1, beat=total), empty)
    return Case("fragment", dict(WORD_BITS=bits, BYTES=length),
                dict(PAST=whole+1, BEATS=total), dict(rst=1, take=1, beat=width),
                dict(complete=1, tail=1), dict(complete_q=1, tail_q=1), rows)


MEASURE = [classify(*args) for args in (
    (70, 10, 9, 54), (40, 8, 10, 30), (7, 1, 2, 3), (84, 7, 84, 84), (124, 31, 6, 8))]
EDIT = [fragment(*args) for args in (
    (32, 23), (24, 6), (64, 1), (8, 16), (40, 39), (56, 56), (16, 17))]
