"""Cycle oracle for a registered frame merger. Only a pre-edge grant consumes an offer."""
from collections import Counter
from random import Random


def inputs(k):
    return dict(clk=1, rst=1, req=2, a=2, b=2, ta=k, tb=k, ready=1)


def outputs(k):
    return dict(grant=2, valid=1, frame=k+2, fault=1)


def calendar():
    # After a zero frame, keep both sources waiting, replace the slot, then cancel.
    yield 1, 0, 0
    for ready in (0, 0, 1, 0, 1, 1):
        yield 0, 3, ready
    yield 1, 3, 1
    choices = Random(728)
    for _ in range(248):
        yield int(choices.randrange(43) == 0), choices.randrange(4), choices.randrange(2)
    # At most two pending offers and one undelivered frame.
    for _ in range(4):
        yield 0, 0, 1


def trace(k):
    rng = Random(k)
    pending = [None, None]
    last, slot = 1, None
    rows, counts = [], Counter()
    for sample, (rst, offers, ready) in enumerate(calendar(), start=1):
        for i in range(2):
            if (offers >> i) & 1 and pending[i] is None:
                pending[i] = (i, rng.randrange(4), rng.getrandbits(k))
        if sample == 2:
            pending = [(0, 0, 0), (1, 3, (1 << k)-1)]
        values = [p if p else (i, 0, 0) for i, p in enumerate(pending)]
        req = sum(1 << i for i in range(2) if pending[i] is not None)
        pins = dict(rst=rst, req=req, a=values[0][1], b=values[1][1],
                    ta=values[0][2], tb=values[1][2], ready=ready)

        def observe():
            grant = 0
            if not slot or ready:
                for i in (1-last, last):
                    if req & (1 << i):
                        grant = 1 << i
                        break
            code, data = slot[1:] if slot else (0, 0)
            return dict(grant=grant, valid=int(slot is not None),
                        frame=code * (1 << k) + data, fault=int(code == 3))

        before = observe()
        if rst:
            counts["cancelled"] += int(slot is not None)
            last, slot = 1, None
        else:
            if slot and ready:
                counts[f"delivered_{slot[0]}"] += 1
                counts[f"code_{slot[1]}"] += 1
                counts["zero_delivered"] += int(slot[1:] == (0, 0))
                counts["replaced"] += int(before["grant"] != 0)
                slot = None
            if slot:
                counts["stalled"] += 1
            if before["grant"]:
                last = before["grant"] - 1
                slot = pending[last]
                counts["accepted"] += 1
                counts["contested"] += int(req == 3)
        # Re-evaluate using exactly the same input pins, before advancing senders.
        row = dict(inputs=pins, expect=observe())
        if rows:
            row["before"] = before
        rows.append(row)
        if rst:
            pending = [None, None]
        elif before["grant"]:
            pending[last] = None

    required = ("contested", "cancelled", "stalled", "replaced", "delivered_0", "delivered_1",
                "zero_delivered", "code_0", "code_1", "code_2", "code_3")
    if slot or any(pending) or not all(counts[name] for name in required):
        raise ValueError(f"insufficient coverage: {counts}")
    if counts["accepted"] != counts["delivered_0"] + counts["delivered_1"] + counts["cancelled"]:
        raise ValueError(f"conservation failure: {counts}")
    return rows, dict(counts)


def vectors(k):
    return trace(k)[0]
