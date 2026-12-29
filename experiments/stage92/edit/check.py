from collections import deque
from random import Random


def vectors():
    pending = deque([None] * 3)
    rng = Random(485)
    words = [0, 1, 2, 3, 4, 5, 6, 7, 511, 512, 1023, 1020, 1012] + list(range(1024))

    def expected():
        value = pending[0]
        word, diff, fraction = value or (0, 0, 0)
        return dict(valid=int(value is not None), word=word, changed=diff, inexact=fraction)

    for i in range(len(words) * 3 + 5):
        rst = int(i in (0, 41, 197, 1024, 1037, 2094, 3115))
        advance = int(i < len(words) or i % 13 not in (2, 3, 7))
        accept = int(i < len(words) or (i % 9 != 3 and i < 3111))
        raw, old = words[i % len(words)], rng.randrange(256)
        mask = 255 if i < len(words) else rng.randrange(256)
        row = dict(inputs=dict(rst=rst, advance=advance, accept=accept, raw=raw, old=old, mask=mask))
        if i:
            row["before"] = expected()
        x = raw - 1024 if raw >= 512 else raw
        word = (round(x / 8) & mask) | (old & ~mask)
        if rst:
            pending = deque([None] * 3)
        elif advance:
            pending.popleft()
            pending.append((word, int(old != word), int(x % 8 != 0)) if accept else None)
        yield dict(row, expect=expected())
