"""Treat the DUT as a queue of timed packets, without modelling its network."""
from collections import Counter
from itertools import product
from random import Random

SOURCES = tuple(f"examples/sortnet/{name}.xdl" for name in ("Sort8", "Record", "Exchange"))
RECORD, EXCHANGE = "Record$KEY$4$TAG$4", "Exchange$KEY$4$TAG$4"
CHILDREN = {f"lane$gen${i}": RECORD for i in range(8)}
CHILDREN.update({f"cmp$gen${level}${pair}": EXCHANGE for level in range(6) for pair in range(4)})
GRAPH = {"Sort8": CHILDREN, RECORD: {}, EXCHANGE: {}}
INPUTS = dict(rst=1, valid_in=1, size_in=4, keys_in=32, tags_in=32)
OUTPUTS = dict(valid_out=1, size_out=4, keys_out=32, tags_out=32)
SEED = 82731
FAULTS = {
    "reverse_ties": ("Record.xdl", "rank = rank,", "rank = rank ^ 7,",
                     (4, "after", "tags_out", 0x01234567, 0x76543210)),
    "pad_leak": ("Sort8.xdl", "pad = size_in <= i", "pad = size_in < i",
                 (5, "after", "keys_out", 0x000ffc31, 0x000fc310)),
}


def pack(items, width=4):
    return sum(item << (width*i) for i, item in enumerate(items))


def result(pins, key_bits=4, tag_bits=4):
    n = pins["size_in"]
    if not 0 <= n <= 8:
        raise ValueError("invalid length")
    items = [((pins["keys_in"] >> (key_bits*i)) & ((1 << key_bits) - 1),
              (pins["tags_in"] >> (tag_bits*i)) & ((1 << tag_bits) - 1))
             for i in range(n)]
    items.sort(key=lambda pair: pair[0])
    return dict(valid_out=1, size_out=n, keys_out=pack((k for k, _ in items), key_bits),
                tags_out=pack((t for _, t in items), tag_bits))


def suite():
    rng = Random(SEED)
    zero = dict.fromkeys(OUTPUTS, 0)
    rows, pending, lengths = [], {}, Counter()
    flushed = bubbles = peak = burst = 0

    def edge(keys=(), tags=None, *, valid=1, reset=0):
        nonlocal flushed, bubbles, burst, peak
        n = len(keys)
        if tags is None:
            tags = rng.sample(range(15), n)
        if len(tags) != n:
            raise ValueError("one tag per lane")
        pins = dict(rst=reset, valid_in=valid, size_in=n,
                    keys_in=pack(keys), tags_in=pack([*tags, *([15]*(8-n))]))
        tick = len(rows)
        if reset:
            flushed += len(pending)
            pending.clear()
        elif valid:
            pending[tick+2] = result(pins)
            lengths[n] += 1
        else:
            bubbles += 1
        burst = burst + 1 if valid and not reset else 0
        peak = max(peak, burst)
        after = pending.pop(tick, zero)
        rows.append((pins, after, rows[-1][1] if rows else zero))

    edge(reset=1)
    edge([15]*8, list(reversed(range(8))))
    edge([15, 1, 12, 3, 15], [2, 9, 0, 7, 4])
    edge([0, 15, 0, 15], [5, 5, 5, 5])
    for n in range(9):
        for keys in product((0, 15), repeat=n):
            edge(keys)
    edge(valid=0)
    edge([9, 4, 2])
    edge([8, 8, 1, 9, 0, 0, 15])
    edge([1, 0], reset=1)
    for _ in range(128):
        edge([rng.randrange(16) for _ in range(rng.randrange(9))], valid=int(rng.randrange(4) != 0))
    for _ in range(3):
        edge(valid=0)
    delivered = sum(out["valid_out"] for _, out, _ in rows)
    if pending or delivered + flushed != lengths.total():
        raise ValueError("undrained or duplicated packets")
    return rows, dict(lengths={str(i): lengths[i] for i in range(9)}, accepted=lengths.total(),
                      flushed=flushed, delivered=delivered, bubbles=bubbles, full_rate=peak,
                      binary_patterns=sum(2**n for n in range(9)))
