"""Independent unsigned and transaction models for varying elaboration shapes."""

from collections import deque
from itertools import product
from pathlib import Path
from random import Random

from ..stage13.cases import Case
from ..stage94 import spec

HERE = Path(__file__).resolve().parent


def pack(values, width):
    return sum(x << (width * i) for i, x in enumerate(values))


def tree(n, w):
    rng = Random(9600 + n)
    maximum = (1 << w) - 1
    words = [[0] * n, [maximum] * n, [1 << (w - 1)] * n]
    for i in range(n):
        row = [0] * n
        row[i] = maximum
        words.append(row)
    if n*w <= 9:
        words.extend(product(range(1 << w), repeat=n))
    else:
        words.extend([rng.getrandbits(w) for _ in range(n)] for _ in range(64))
    rows = [(dict(words=pack(row, w)), dict(total=sum(row))) for row in words]
    return Case("sum_tree", dict(N=n, W=w), dict(words=n*w),
                dict(total=w + max(1, (n - 1).bit_length())), rows)


def selection(n, m, w, layout, k):
    rng = Random(9610 + n + m)
    rows = []

    def add(values, selectors):
        physical = values if layout == 1 else reversed(values)
        data = [values[i] if i < n else 0 for i in selectors]
        hits = [int(i < n) for i in selectors]
        pins = dict(words=pack(physical, w), indices=pack(selectors, k))
        rows.append((pins, dict(picked=pack(data, w), hit=pack(hits, 1))))

    tags = [(i + 1) % (1 << w) for i in range(n)]
    for sel in range(1 << k):
        add(tags, [sel] * m)
        add([0] * n, [sel] * m)
        add(tags, [(sel + j) % (1 << k) for j in range(m)])
    for _ in range(96):
        add([rng.getrandbits(w) for _ in range(n)], [rng.getrandbits(k) for _ in range(m)])

    for name, (r, c) in spec.ARRAY.items():
        if (n, m, w, k) != (c, r, 7, 3):
            continue
        # Replay the 94 reference's matrix sums one source row at a time,
        # broadcasting one selected column to every output of this row's router.
        for inputs, _, ref in spec.cases(name):
            for i in range(r):
                words = [ref["total"] >> (w * (i * c + j)) & 127 for j in range(c)]
                add(words, [inputs["col"]] * m)
                cell = ref["picked"] >> (w * i) & 127
                if rows[-1][1] != dict(picked=pack([cell] * m, w), hit=ref["hit"] * ((1 << m)-1)):
                    raise ValueError(f"{name}: column mismatch in row {i}")
    return Case("crossbar", dict(N=n, M=m, W=w, L=layout, K=k),
                dict(words=n*w, indices=m*k), dict(picked=m*w, hit=m), rows)


def pipeline(n, w):
    rng = Random(9620 + n)
    rows = []
    slots = [None] * n
    inflight = deque()
    offer = None
    counts = dict(accepted=0, delivered=0, reset=0, flushed=0, blocked=0, replaced=0)

    def move():
        """Make room from downstream to upstream. Each token moves at most once."""
        moved = slots.copy()
        if take:
            moved[-1] = None
        if not flush:
            for i in range(n-1, 0, -1):
                if moved[i] is None and not stop & (1 << i):
                    moved[i], moved[i - 1] = moved[i - 1], None
        ready = moved[0] is None and not (stop & 1 or flush)
        pins = dict(src_ready=int(ready), dst_valid=int(slots[-1] is not None and not flush),
                    dst_data=slots[-1] or 0)
        return pins, moved

    for t in range(320 + 2*n):
        rst = int(t in (0, 111, 177))
        flush = int(t in (n+7, 94, 111, 222))
        stop = (0 if t < n+4 or t >= 318 else
                1 << (t % n) if t < n+16 else rng.getrandbits(n) & rng.getrandbits(n))
        take = int(n+2 <= t < n+18 or t >= 318 or (t >= n+18 and rng.randrange(4) > 0))
        if t < 316 and offer is None and (t < n+20 or rng.randrange(4)):
            offer = t % (1 << w)
        stim = dict(rst=rst, flush=flush, stop=stop, src_valid=int(offer is not None),
                    src_data=offer if offer is not None else rng.getrandbits(w), dst_ready=take)
        before, moved = move()
        if rst or flush:
            counts["reset" if rst else "flushed"] += len(inflight)
            slots = [None] * n
            inflight.clear()
            offer = None
        else:
            pop = take and before["dst_valid"]
            if pop:
                if before["dst_data"] != inflight.popleft():
                    raise ValueError(f"out-of-order word at t={t}")
                counts["delivered"] += 1
            if offer is not None:
                if before["src_ready"]:
                    counts["accepted"] += 1
                    counts["replaced"] += int(pop and len(inflight) == n-1)
                    inflight.append(offer)
                    moved[0], offer = offer, None
                else:
                    counts["blocked"] += 1
            slots = moved
        if [x for x in reversed(slots) if x is not None] != list(inflight):
            raise ValueError(f"outstanding transfer discrepancy at t={t}")
        rows.append((stim, move()[0], before))
    if inflight or offer is not None or min(counts.values()) == 0:
        raise ValueError((counts, slots))
    case = Case("pipeline", dict(N=n, W=w),
                dict(clk=1, rst=1, flush=1, stop=n, src_data=w, src_valid=1, dst_ready=1),
                dict(src_ready=1, dst_data=w, dst_valid=1), rows, (w+1)*n)
    return case, counts


def cases():
    for n, w in ((5, 3), (1, 1), (3, 3), (8, 17), (17, 1), (3, 65), (3, 129)):
        yield tree(n, w), {}
    for shape in ((5, 3, 7, 1, 3), (1, 1, 1, 1, 1), (4, 4, 7, 1, 3),
                  (4, 3, 5, 2, 2), (3, 5, 17, 2, 2), (5, 3, 7, 2, 3)):
        yield selection(*shape), {}
    for n, w in ((3, 8), (1, 1), (5, 17), (1, 65), (3, 129)):
        yield pipeline(n, w)
