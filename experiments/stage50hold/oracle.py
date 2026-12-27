"""Independent arithmetic and a receipt queue with an account updated on settlement."""
import random

WIDTHS = ((1, 4), (3, 2), (5, 7), (10, 6), (13, 9))
FAULTS = dict(gross=2, adjust=3, high=2, extend=5, stall=4, cancel=6)


def signed(value, width):
    return value if value < 2**(width-1) else value-2**width


def rows(a, b):
    w = a + b
    ma, mb = 2**a-1, 2**b-1
    pending = []
    balance = 0
    seq = 0

    def beat(count=0, rate=0, diff=0, pnl=0, offer=1, take=1, cancel=0, rst=0):
        nonlocal seq, balance
        inputs = dict(count=count, rate=rate, diff=diff, pnl=pnl, receipt=seq % 8,
                      offer=offer, take=take, cancel=cancel, rst=rst)

        def observe():
            gross, adjust, tag = pending[0] if pending else (0, 0, 0)
            return dict(available=int(not pending or take), present=int(bool(pending)),
                        gross=gross, adjust=adjust % 2**w, tag=tag, balance=balance % 2**(w+1))

        before = observe()
        if rst or cancel:
            pending.clear()
            if rst:
                balance = 0
        else:
            if pending and take:
                money, adjustment, _ = pending.pop()
                balance += money + adjustment
            if not pending and offer:
                pending.append((count*rate, signed(diff, a)*signed(pnl, b), seq % 8))
        if offer and (before["available"] or cancel or rst):
            seq += 1
        return dict(inputs=inputs, before=before, expect=observe())

    yield beat(rst=1)
    yield beat(ma, mb)
    yield beat(0, 0, ma, 1)
    yield beat(1, 1, take=0)
    yield beat(1, 1)
    yield beat(cancel=1)
    yield beat(0, 0, (ma+1)//2, (mb+1)//2)
    yield beat(offer=0)
    yield beat(ma, mb, ma, mb)
    yield beat(rst=1, cancel=1)
    for _ in range(6):
        yield beat(ma, mb, ma, mb)
    for x in sorted({0, 1, ma//2, (ma+1)//2, ma}):
        for y in sorted({0, 1, mb//2, (mb+1)//2, mb}):
            yield beat(x, y, ma-x, mb-y)
    if w <= 12:
        for x in range(ma+1):
            for y in range(mb+1):
                yield beat(x, y, x, y)

    rng = random.Random(a*1234 + b)
    held = None
    for _ in range(256):
        if not held:
            held = [rng.randrange(2**width) for width in (a, b, a, b)]
            held.append(int(rng.randrange(5) != 0))
        row = beat(*held, take=rng.randrange(2), cancel=int(rng.randrange(17) == 0),
                   rst=int(rng.randrange(37) == 0))
        yield row
        if not held[-1] or row["before"]["available"] or row["inputs"]["cancel"] or row["inputs"]["rst"]:
            held = None
    if held:
        yield beat(*held)
    yield beat(offer=0)
    yield beat(offer=0)
    assert not pending
