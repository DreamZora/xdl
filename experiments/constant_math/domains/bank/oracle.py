"""A byte array, not a model of the physical RAM or its parameter arithmetic."""

from itertools import product

# one byte; page smaller than a word; exact fit; one-byte and longer tails
SHAPES = [(1, 8), (1, 32), (6, 24), (9, 32), (14, 24)]


def trace(size, width):
    page = bytearray(size)
    word = width // 8
    starts = list(range(0, size, word))
    addr_width = max(1, (len(starts) - 1).bit_length())
    q = 0
    rows = []

    def cycle(row, re=0, we=0, data=0, rst=0):
        nonlocal q
        entry = dict(inputs=dict(rst=rst, row=row, re=re, we=we, data=data))
        if rows:
            entry["before"] = dict(q=q)
        if rst:
            q = 0
        elif row < len(starts):
            lo = starts[row]
            hi = min(lo + word, size)
            if re:
                q = int.from_bytes(page[lo:hi], "little")
            if we:
                page[lo:hi] = data.to_bytes(word, "little")[:hi - lo]
        entry["expect"] = dict(q=q)
        rows.append(entry)

    ones = (1 << width) - 1
    cycle(0, rst=1)
    # No read before initialisation. Nonzero upper lanes reveal dirty padding.
    for r in range(len(starts)):
        cycle(r, we=1, data=ones - r)
    for r in reversed(range(len(starts))):
        cycle(r, re=1)
    for r, re, we in product(range(1 << addr_width), range(2), range(2)):
        cycle(r, re, we, (r * 73 + 257 * re + 11 * we) & ones)
    # Reset clears q, masks the simultaneous write and preserves the page.
    cycle(len(starts) - 1, re=1, we=1, data=ones, rst=1)
    for r in range(len(starts)):
        cycle(r, re=1)
    return addr_width, len(starts), rows
