"""Frozen independent contract: two-digit multiplexed hexadecimal readout."""

from itertools import product
from random import Random

# The low bit drives A. Numeric literals in the hardware are not the oracle.
SHAPES = ("abcdef", "bc", "abdeg", "abcdg", "bcfg", "acdfg", "acdefg", "abc",
          "abcdefg", "abcdfg", "abcefg", "cdefg", "adef", "bcdeg", "adefg", "aefg")
FAULTS = {
    "stroke": "remove segment g from digit 6",
    "select": "select the other digit instead, without moving the segment byte",
    "bypass": "snapshot the arriving write at a frame boundary instead of the old mailbox",
    "blank": "incorrectly enable the low digit during low preparation",
    "overflow": "replace digit 8's seven-bit glyph with 128, must reject instead of truncating",
    "untyped": "remove the glyph annotation with no width anchors, must reject",
}


def stimuli():
    # reset, advance, load, word
    yield 1, 1, 1, 4095
    yield 0, 0, 1, 0xc16
    yield 0, 1, 1, 0xf89
    yield 0, 0, 1, 0xe54
    yield 0, 1, 0, 0
    yield 0, 0, 0, 0
    yield 0, 1, 0, 0
    yield 0, 1, 0, 0
    yield 0, 1, 0, 0
    yield 0, 1, 0, 0
    yield 1, 0, 0, 0
    for digit, dots, enables in product(range(16), range(4), (3, 2, 1, 0)):
        word = ((enables << 10) | (dots << 8) | ((15-digit) << 4) | digit)
        yield 0, 0, 1, word
        for _ in range(4):
            yield 0, 1, 0, 4095-word
    rng = Random(0x245acc)
    for i in range(512):
        yield int(i in (17, 149, 231, 333, 400)), rng.randrange(2), rng.randrange(2), rng.randrange(4096)
    yield 0, 1, 1, 0
    for _ in range(8):
        yield 0, 1, 0, 4095


def reference(fault=None):
    """Advance one two-slot schedule per digit, snapshot only at the low preparation."""
    pending = frame = 0
    schedule = (("low", False), ("low", True), ("high", False), ("high", True))
    transfers = 0
    result = []

    def view():
        name, drive = schedule[(transfers-1) % len(schedule)]
        side = int(name == "high")
        enabled = frame >> (10+side) & 1
        digit = frame >> (side*4) & 15
        dots = frame >> (8+side) & 1
        pattern = SHAPES[digit]
        if fault == "stroke" and digit == 6:
            pattern = pattern.replace("g", "")
        if fault == "blank" and side == 0:
            drive = True
        segments = sum(1 << n for n, letter in enumerate("abcdefg") if letter in pattern)
        chosen = 1 << ((1-side) if fault == "select" else side)
        return dict(segments=(segments + dots*128) if enabled else 0,
                    select_digit=chosen if enabled and drive else 0)

    for rst, advance, load, word in stimuli():
        pins = dict(rst=rst, advance=advance, load=load, word=word)
        before = view()
        if rst:
            pending = frame = transfers = 0
        else:
            if advance:
                if transfers % len(schedule) == 0:
                    frame = word if fault == "bypass" and load else pending
                transfers += 1
            if load:
                pending = word
        result.append((pins, view(), before))
    return result


def difference(fault):
    for sample, (good, bad) in enumerate(zip(reference(), reference(fault), strict=True), 1):
        for index, phase in ((2, "before"), (1, "after")):
            for pin, want in good[index].items():
                got = bad[index][pin]
                if got != want:
                    return sample, phase, pin, want, got
    raise ValueError(f"undetected fault {fault}")
