"""Independent reference for masked palette edits and split sample acquisition."""

from random import Random

COLORS = (1, 8, 3, 7, 11, 9, 14, 0, 13, 4, 10, 15, 2)
ALTERNATE = tuple(15 - c for c in COLORS)
IMAGES = {"COLORS": "colors.hex", "LEVELS": "levels.hex"}


def palette(n, colors):
    """One table, two views of the same transaction, and an independent response curve."""
    rng = Random(141)
    cells = list(colors)
    old = new = delayed = 0

    def outputs():
        return dict(prior=old, preview=new, intensity=5 + new**2, delayed=delayed)

    for i in range(n):
        rst = int(not i % 97)
        show = int(i % 5 != 2)
        pixel = (i - 1) % 16
        paint = int(i % 7 != 3)
        slot = pixel if i % 3 else rng.randrange(16)
        mask = (0, 15, 3, 7, 10, 4, 13, 9)[(i // 16 + i) % 8]
        shade = rng.randrange(16)
        inputs = dict(rst=rst, show=show, pixel=pixel, paint=paint, slot=slot, shade=shade, mask=mask)
        row = dict(inputs=inputs)
        if i:
            row["before"] = outputs()
        if rst:
            old = new = delayed = 0
        else:
            if show:
                delayed = 5 + old**2
                old = cells[pixel] if pixel < len(cells) else 0
            if paint and slot < len(cells):
                for bit in range(4):
                    if mask >> bit & 1:
                        cells[slot] = (cells[slot] & ~(1 << bit)) | (shade & (1 << bit))
            if show:
                new = cells[pixel] if pixel < len(cells) else 0
        yield row | {"expect": outputs()}


def capture(n):
    """A coarse and fine measurement have separate write strobes and validity."""
    rng = Random(141)
    fine = [None] * 7
    coarse = [None] * 7
    for i in range(n):
        clear_n = int(i % 113 != 0)
        if 0 < i <= 14:
            # Fill the two halves separately. At the second strobe the lower
            # six bits are observable even though the upper ones are still X.
            address = (i - 1) // 2
            lanes = 1 if i % 2 else 2
            cursor = 7 if i % 2 else address
            wide = 0
        else:
            address = rng.randrange(8)
            lanes = rng.randrange(4)
            cursor = rng.randrange(8) if i >= 15 else 7
            wide = rng.randrange(2)
        sample = rng.randrange(4096)

        def read():
            if cursor == 7:
                return 0
            return fine[cursor] + (64 * coarse[cursor] if wide else 0)

        row = dict(inputs=dict(clear_n=clear_n, sample=sample, lanes=lanes,
                               address=address, cursor=cursor, wide=wide))
        if i:
            row["before"] = dict(reading=read())
        if clear_n and address < len(fine):
            if lanes & 1:
                fine[address] = sample % 64
            if lanes & 2:
                coarse[address] = sample // 64
        yield row | {"expect": dict(reading=read())}


def rows(name, n, colors=COLORS):
    return list(palette(n, colors) if name == "palette" else capture(n))
