"""Independent positional oracles for the crop and outgoing link."""
from random import Random

from experiments.constant_math.hold.fixtures import Case, clock


def readings(width):
    if width <= 9:
        return list(range(1 << width))
    mask = (1 << width) - 1
    single = [1 << k for k in range(width)]
    rng = Random(width)
    return [0, mask, *single, *(x ^ mask for x in single), *(rng.getrandbits(width) for _ in range(88))]


def split(value, widths):
    bits = f"{value:0{sum(widths)}b}"
    fields = []
    for n in widths:
        fields.append(bits[-n:])
        bits = bits[:-n]
    assert not bits
    return fields


def crop(base, profile, group, fault=None):
    widths = [3, base, base + 2, 1]
    rows = []
    w = widths[profile - 1]
    state = 0
    for n, value in enumerate(readings(sum(widths))):
        fields = split(value, widths)
        band = fields[profile - 1]
        blocks = [band[::-1][i:i+group][::-1] for i in range(0, len(band), group)]
        flags = "".join(field[0] for field in reversed(fields))
        if fault == "first":
            blocks[-1] = blocks[0][-len(blocks[-1]):]
        if fault == "flags":
            flags = "".join(field[-1] for field in reversed(fields))
        report = int(flags + band + blocks[-1], 2)
        if n % 37 == 0:
            clock(rows, dict(rst=1, take=1, stripe=value), dict(stamp=0))
            state = 0
        if n % 5 == 2:
            if fault == "pause":
                state = report
            clock(rows, dict(rst=0, take=0, stripe=value), dict(stamp=state))
        state = report
        clock(rows, dict(rst=0, take=1, stripe=value), dict(stamp=state))
    out = 4 + w + len(blocks[-1])
    return Case("crop", dict(BASE=base, PROFILE=profile, GROUP=group), {},
                dict(rst=1, take=1, stripe=sum(widths)), dict(stamp=out), dict(saved=out), rows)


def line(base, edited):
    widths = [2, base, 1, 2*base + 1] if edited else [2, base, 2*base + 1]
    rows = []
    state = 0
    for n, value in enumerate(readings(sum(widths))):
        fields = split(value, widths)
        if n % 43 == 0:
            state = 0
            clock(rows, dict(rst=1, emit_word=1, payload=value), dict(frame=state))
        if n % 7 == 3:
            clock(rows, dict(rst=0, emit_word=0, payload=value), dict(frame=state))
        words = []
        for i, field in enumerate(fields):
            marker = field[0] if edited else field[-1]
            words.append(marker + field)
        state = int("".join(reversed(words)), 2)
        clock(rows, dict(rst=0, emit_word=1, payload=value), dict(frame=state))
    size = sum(widths) + len(widths)
    return Case("framer", dict(BASE=base), {}, dict(rst=1, emit_word=1, payload=sum(widths)),
                dict(frame=size), dict(saved=size), rows)


CROPS = [crop(*config) for config in (
    (5, 3, 3), (1, 1, 1), (1, 2, 3), (1, 3, 3), (1, 4, 1), (6, 2, 3),
    (6, 3, 3), (3, 4, 7), (31, 3, 8), (64, 2, 9), (65, 3, 16))]
BASES = (4, 1, 2, 7, 17, 43)
EDIT = [line(base, True) for base in BASES]
