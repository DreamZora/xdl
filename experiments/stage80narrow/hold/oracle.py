"""Credit difference packets independently scheduled from integer division."""
from collections import Counter

from ...stage13.cases import Case

FAULT = (2, "after", "data_out", 127, 255)


def packet(delta):
    limit = 128 if delta < 0 else 127
    count, remainder = divmod(abs(delta), limit)
    parts = [limit] * count
    if remainder or not parts:
        parts.append(remainder)
    return [(-p if delta < 0 else p) % 256 for p in parts]


def trace(*, width=8, extra=()):
    pending, rows, counts = [], [], Counter()

    def pins():
        return dict(ready_in=int(not pending), valid_out=int(bool(pending)),
                    data_out=pending[0] if pending else 0, more=int(len(pending) > 1))

    def step(returned, used, valid, ready, reset=0):
        before = pins()
        inputs = dict(rst=reset, returned=returned, used=used, valid_in=valid, ready_out=ready)
        if reset:
            counts["cancelled_words"] += len(pending)
            pending.clear()
        elif pending:
            if ready:
                counts["delivered"] += 1
                pending.pop(0)
            else:
                counts["stalled"] += 1
        elif valid:
            counts["accepted"] += 1
            pending.extend(packet(returned-used))
        rows.append((inputs, pins(), before))

    step(0, 0, 0, 0, 1)
    step(255, 0, 1, 0)
    step(0, 0, 0, 1)
    step(0, 0, 0, 0)
    step(0, 0, 0, 1, 1)
    span = 1 << width
    for delta in (*range(-255, 256), *extra):
        offset = (delta % span) % (span-abs(delta)) if delta else span-1
        returned = offset + max(0, delta)
        used = offset + max(0, -delta)
        while pending:
            step(returned, used, 1, int(len(rows) % 5 not in (0, 1)))
        step(returned, used, 1, 1)
    while pending:
        step(0, 0, 0, 1)
    return (Case("CreditDelta", {}, dict(clk=1, rst=1, returned=width, used=width, valid_in=1, ready_out=1),
                 dict(ready_in=1, valid_out=1, data_out=8, more=1), rows, state_bits=width+2), dict(counts))
