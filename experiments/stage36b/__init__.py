"""External reference for the Xumi palette, independent of image and stimulus files."""

import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
PROJECT = HERE / "project"
INPUTS = ("clk", "rst", "show", "index", "edit", "entry", "color", "channels")


def palette(alt=False):
    # Each odd multiplier permutes the 16 intensities. Invert the second palette.
    return [sum((m*i+c) % 16 << shift for m, c, shift in ((5, 1, 8), (3, 4, 4), (7, 9, 0)))
            ^ (0xfff if alt else 0) for i in range(16)]


def image(alt=False):
    return "".join(f"{word:03x}\n" for word in palette(alt))


def cycles():
    # The first active edge attempts to overwrite the table while in reset.
    yield 1, 1, 2, 1, 2, 0x123, 7
    for i in range(16):
        yield 0, 1, i, 0, i, 0x111, 7
    # Each mask writes each slot. The last update replaces the full word.
    for lanes in range(8):
        for i in range(16):
            yield 0, 1, i, 1, i, (i*241+lanes*0x155) % 4096, lanes
    for i in range(16):
        yield 0, i % 2, (i+5) % 16, 1, i, 0x600 + 3*i, 2
    for i in range(16):
        yield 0, 1, i, 0, i, 0, 7
    for i in range(16):
        yield 1, 1, i, 1, i, 0, 7
    for i in range(16):
        yield 0, 1, i, 0, i, 0, 0


def events(alt=False):
    table = palette(alt)
    valid = rgb = None

    def step(*inputs):
        return dict(inputs=dict(zip(INPUTS, inputs, strict=True)),
                    expect=dict(preview=table[inputs[3]], valid=valid, rgb=rgb))

    for i in range(16):
        yield step(0, 0, 0, i, 0, 0, 0, 0)
    for rst, show, index, edit, entry, color, channels in cycles():
        yield step(0, rst, show, index, edit, entry, color, channels)
        if rst:
            valid = rgb = 0
        else:
            valid = show
            if show:
                rgb = table[index]
            if edit:
                # Keep or replace each hex digit in the displayed R, G, B order.
                old, new = f"{table[entry]:03x}", f"{color:03x}"
                table[entry] = int("".join(new[j] if channels & (4 >> j) else old[j]
                                           for j in range(3)), 16)
        yield step(1, rst, show, index, edit, entry, color, channels)


def trace(rows):
    return "".join(json.dumps(row, separators=(",", ":"))+"\n" for row in rows)
