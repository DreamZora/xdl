"""Independent flat table of per-bit values. No bank index or Xumi in this model."""
from collections import Counter
from hashlib import sha256
import json
from random import Random

from ..stage8b.storage.oracle import word
from . import LINE


def actions(c):
    # Reset, masked first write, boundary, hold, reset while writing, recovery.
    yield 1, 1, 0, 1, 0, c.full, c.full
    yield 0, 1, 0, 0, 0, 0, 0
    yield 0, 1, 0, 1, 0, 0xBAD & c.full, 0x555 & c.full
    yield 0, 1, 0, 0, 0, 0, 0
    yield 0, 1, c.low, 0, c.low, 0, 0
    yield 0, 1, c.low, 1, c.low, c.full, c.full
    yield 0, 0, 0, 1, 0, 0, c.full
    yield 1, 1, c.low, 1, c.low, 0, c.full
    yield 0, 1, c.low, 0, c.low, 0, 0
    yield 0, 1, 0, 0, 0, 0, 0
    # A distinct initial word per legal row. All address codes are exercised.
    for r in range(8):
        yield 0, 1, r, 1, r, 17*r+1, c.full
    for r in range(8):
        for w in ([r] if c == LINE else range(8)):
            for re in (0, 1):
                for we in (0, 1):
                    yield 0, re, r, we, w, 19*r+7*w, 0xAAA & c.full
    # Every mask collides on both sides of the boundary.
    for mask in range(c.full+1):
        for r in (c.low-1, c.low):
            yield 0, 1, r, 1, r, (mask*73+97*r) & c.full, mask
    rng = Random(4609)
    for i in range(1024):
        r = rng.randrange(8)
        yield (int(i % 151 == 0), rng.randrange(2), r, rng.randrange(2),
               r if c == LINE else rng.randrange(8), rng.randrange(c.full+1), rng.randrange(c.full+1))
    for r in range(8):
        yield 0, 1, r, 0, r, 0, 0


def generate(c):
    cells = [[None]*c.width for _ in range(c.depth)]
    q = {"hit": word(0, 0), c.pin: word(0, 0)}
    zero = {"hit": word(0, 1), c.pin: word(0, c.full)}
    rows = []
    counts = Counter()
    for rst, re, r, we, w, value, mask in actions(c):
        if c == LINE:
            pins = dict(rst=rst, advance=re, column=r, replace=we, pixel=value, mask=mask)
            we &= re
        else:
            pins = dict(rst=rst, lookup=re, destination=r, patch=we, slot=w, path=value, mask=mask)
        before = q
        if rst:
            q = zero
            counts["reset"] += 1
        else:
            old = cells[r][:] if r < c.depth else None
            if we and w < c.depth:
                counts["updates"] += 1
                for bit in range(c.width):
                    if mask & (1 << bit):
                        cells[w][bit] = (value >> bit) & 1
                if re and r == w:
                    counts["collisions"] += 1
                    counts["partial_collisions"] += int(mask not in (0, c.full))
                elif re and old:
                    counts["different_rows"] += 1
                    counts["different_banks"] += int((r < c.low) != (w < c.low))
            elif we:
                counts["invalid_write"] += 1
            if re and old:
                row = old if c == LINE else cells[r]
                known = sum(1 << i for i, v in enumerate(row) if v is not None)
                data = sum(1 << i for i, v in enumerate(row) if v)
                q = {"hit": word(1, 1), c.pin: word(data, known)}
            elif re:
                q = zero
                counts["invalid_read"] += 1
            else:
                counts["held"] += 1
                counts["write_while_held"] += int(we and w < c.depth)
        counts["unknown"] += int(q[c.pin]["known"] == 0)
        counts["partial"] += int(0 < q[c.pin]["known"] < c.full)
        rows.append(dict(inputs=pins, before=before, after=q))
    raw = json.dumps(rows, separators=(",", ":"), sort_keys=True).encode()
    return rows, dict(samples=len(rows), sha256=sha256(raw).hexdigest(), **counts)
