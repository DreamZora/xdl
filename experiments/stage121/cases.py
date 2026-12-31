"""Independent pixel encodings and sample-window models, with no Xumi input."""

from collections import deque
from random import Random

from ..stage13.cases import Case


def octets(pixel, alpha):
    # Evaluate the two wire formats by their specified masks and shifts.
    def five(x):
        return (x << 3) | (x >> 2)

    blue = five(pixel & 31)
    if alpha:
        green = five((pixel >> 5) & 31)
        red = five((pixel >> 10) & 31)
        opacity = 255 if pixel & 0x8000 else 0
    else:
        g = (pixel >> 5) & 63
        green = (g << 2) | (g >> 4)
        red = five(pixel >> 11)
        opacity = 0
    return (opacity << 24) | (red << 16) | (green << 8) | blue


def pixels(alpha):
    rng = Random(121)
    words = [0, *(1 << bit for bit in range(16)), 65535]
    words += [g << 5 for g in range(64)]
    words += [x | (x << (10 if alpha else 11)) for x in range(32)]
    words += [rng.getrandbits(16) for _ in range(256)]
    rows = [(dict(pixel=x), dict(octets=octets(x, alpha))) for x in words]
    return Case("unpack_pixel", {}, dict(pixel=16), dict(octets=32 if alpha else 24), rows)


def scans(limits):
    mask = (1 << len(limits)) - 1
    yield 1, 1, mask
    for raw in (mask, 0):
        for _ in range(max(limits)):
            yield 0, 1, raw
    for i, count in enumerate(limits):
        # A short press, a bounce, then two full transitions with gaps.
        for _ in range(count - 1):
            yield 0, 1, 1 << i
        yield 0, 1, 0
        for raw in (1 << i, 0):
            for _ in range(count):
                yield 0, 0, raw ^ mask
                yield 0, 1, raw
    # Reset with both complete and partial presses pending.
    for _ in range(4):
        yield 0, 1, mask
    yield 1, 0, mask
    rng = Random(121)
    for _ in range(256):
        yield 0, rng.getrandbits(1), rng.getrandbits(len(limits))


def buttons(limits):
    # A key changes only when its last K accepted samples agree.
    history = [deque(maxlen=k) for k in limits]
    stable = 0
    rows = []
    for rst, scan, raw in scans(limits):
        before = dict(filtered=stable)
        if rst:
            stable = 0
            for window in history:
                window.clear()
        elif scan:
            for i, window in enumerate(history):
                bit = 1 << i
                window.append(raw & bit)
                if len(window) == window.maxlen and len(set(window)) == 1:
                    stable = (stable & ~bit) | window[0]
        rows.append((dict(rst=rst, scan=scan, raw=raw), dict(filtered=stable), before))
    bits = sum(1 + (k - 1).bit_length() for k in limits)
    n = len(limits)
    return Case("keys", {}, dict(clk=1, rst=1, scan=1, raw=n), dict(filtered=n), rows, bits)
