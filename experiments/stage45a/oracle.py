"""Observe valid sample histories, independent of the hardware counter expression."""
from collections import Counter
from random import Random

from . import require


def samples(hold):
    def pair(a=1, b=1, *, en_a=1, en_b=1, fast_a=0, fast_b=0, rst=0):
        return dict(en_a=en_a, raw_a=a, fast_a=fast_a,
                    en_b=en_b, raw_b=b, fast_b=fast_b, rst=rst)

    yield pair(rst=1)
    # Reject a pulse one short on A. Reset B one short.
    for _ in range(hold-1):
        yield pair()
    yield pair(a=0)
    yield pair(rst=1)
    for _ in range(hold-1):
        yield pair()
    yield pair(a=0, en_a=0)
    yield pair()
    # A falls one tick earlier than B.
    for _ in range(hold):
        yield pair(0, 0)
    for _ in range(hold-1):
        yield pair()
    # Decreasing a threshold may cross it immediately.
    yield pair(fast_a=1)
    yield pair(0, 1, fast_a=1)
    yield pair(1, 0, en_b=0, fast_a=1)
    yield pair(1, 0, fast_a=1, fast_b=1)
    # Independent enable, sample, profile and reset changes.
    rng = Random(4500+hold)
    for tick in range(512):
        yield pair(*(rng.randrange(2) for _ in range(2)), rst=int(tick % 113 == 0),
                   en_a=rng.randrange(2), en_b=rng.randrange(2),
                   fast_a=rng.randrange(2), fast_b=rng.randrange(2))


def trace(hold):
    history = {side: [] for side in "ab"}
    stable = dict(a=0, b=0)
    rows, counts = [], Counter()
    for tick, pins in enumerate(samples(hold), 1):
        output = {}
        for side, high in (("a", hold), ("b", hold+1)):
            pending = history[side]
            raw = pins["raw_"+side]
            fast = pins["fast_"+side]
            event = 0
            if pins["rst"]:
                counts["reset_partial"] += bool(pending)
                stable[side] = 0
                pending.clear()
            elif not pins["en_"+side]:
                counts["stall_partial"] += bool(pending)
            elif raw == stable[side]:
                counts["cancelled"] += bool(pending)
                pending.clear()
            else:
                pending.append(tick)
                needed = (1 if fast else high-1) + raw
                if len(pending) >= needed:
                    counts[f"{side}_fast{fast}_to{raw}"] += 1
                    counts["over_threshold"] += len(pending) > needed
                    stable[side], event = raw, 1
                    pending.clear()
            output[side] = stable[side]
            output["event_"+side] = event
            output["pending_"+side] = len(pending)
        counts["simultaneous"] += output["event_a"] & output["event_b"]
        counts["single"] += output["event_a"] ^ output["event_b"]
        row = dict(inputs=pins, expect=output)
        if rows:
            row["before"] = rows[-1]["expect"]
        rows.append(row)
    require(len(counts) == 14 and min(counts.values()) > 0, counts)
    return rows, counts
