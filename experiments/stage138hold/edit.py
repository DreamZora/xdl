"""Hidden paired edit: two independently writable thresholds per slot."""
from collections import Counter
from pathlib import Path
from random import Random

from experiments.stage119.__main__ import replay

HERE = Path(__file__).resolve().parent
INPUTS = dict(rst=1, re=3, we=2, ra=12, wa=8, data=24, mask=4)
OUTPUTS = dict(grant=2, collision=1, q=36)


def transactions():
    rng = Random(13802)
    # rst, re, we, read indices, write indices, values and mask
    yield 1, 7, 3, 0, 0, 0, 15
    for i in range(12):
        yield 0, 0, 1, 0, i, 0x123 + 37*i, 3
    yield 0, 4, 1, 0, 0, 0xba, 1
    yield 0, 4, 0, 0, 0, 0, 0
    for i in range(192):
        addr = i % 16
        yield (int(i in (95, 160)), rng.randrange(8), rng.randrange(4),
               rng.choice((rng.randrange(4096), addr * 273)),
               rng.choice((rng.randrange(256), addr * 17)),
               rng.randrange(1 << 24), rng.randrange(16))
    for mask in range(16):
        yield 0, 7, 3, 0x222, 0x22, 0x012fcb, mask
    yield 1, 7, 3, 0x111, 0x11, 0xf, 1
    for i in range(16):
        yield 0, 7, 0, i | (15-i) << 4 | ((i+4)%16) << 8, 0, 0, 0


def model():
    table = [[None, None] for _ in range(12)]
    displayed = [0, 0, 0]
    priority = 0
    rows = []
    stats = Counter()
    for rst, re, we, ra, wa, data, mask in transactions():
        address = [wa & 15, wa >> 4]
        update = [mask & 3, mask >> 2]
        for i in (0, 1):
            if rst or not (we & (1 << i)) or address[i] >= 12:
                update[i] = 0
        conflict = int(address[0] == address[1] and update[0] & update[1] != 0)

        def winner():
            if update[priority]:
                return priority
            return 1-priority if update[1-priority] else None

        def observe():
            who = winner()
            q = sum(v << (12*k) for k, v in enumerate(displayed))
            return dict(grant=dict(value=0 if who is None else 1 << who, known=3),
                        collision=dict(value=conflict, known=1),
                        q=dict(value=q, known=(1 << 36) - 1))

        before = observe() if rows else None
        if rst:
            displayed = [0, 0, 0]
            priority = 0
        else:
            for j in range(3):
                if (re >> j) & 1:
                    idx = (ra >> (4*j)) & 15
                    low, high = table[idx] if idx < 12 else (0, 0)
                    displayed[j] = low + 64*high
                    stats[f"reads_{j}"] += 1
            accepted = winner()
            if accepted is not None:
                stats[f"updates_{accepted}"] += 1
                stats["collision"] += conflict
                stats["partial"] += update[accepted] != 3
                for h in (0, 1):
                    if (update[accepted] >> h) & 1:
                        value = data >> (12*accepted + 6*h)
                        table[address[accepted]][h] = value & 63
                priority = 1-accepted
        rows.append(dict(inputs=dict(rst=rst, re=re, we=we, ra=ra, wa=wa,
                                     data=data, mask=mask), before=before, after=observe()))
    return rows, dict(stats, cycles=len(rows))


def verify(work, compiler, source):
    rows, stats = model()
    stats["costs"] = replay(work, [compiler, source], "thresholds", INPUTS, OUTPUTS, rows)
    return stats
