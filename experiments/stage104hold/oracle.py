"""Compute on mathematical integers; encode wire values only at the boundary."""
from itertools import product
from random import Random

from experiments.constant_math.hold.fixtures import Case, clock


def tuples(widths, full):
    def values(w):
        span = 1 << (w - 1)
        if full:
            return range(-span, span)
        return sorted({-span, -1, 0, 1, span - 1})

    yield from product(*(values(w) for w in widths))
    if not full:
        rng = Random(104 + sum(widths))
        for _ in range(97):
            yield tuple(rng.getrandbits(w) - (1 << (w - 1)) for w in widths)


def ledger(w):
    rows = []
    balance = 0
    mod = 1 << w
    readings = list(tuples((w, w, w + 1), w <= 3))
    Random(104).shuffle(readings)
    samples = [(0, 0, -1), (-1, -1, -1), (0, 0, -1), (-1, 0, -1)] + readings
    for i, (net, trim, limit) in enumerate(samples):
        controls = [(0, 1)]
        if not i % 41:
            controls.insert(0, (1, 1))
        if i % 7 == 2:
            controls.insert(0, (0, 0))
        for reset, take in controls:
            last = balance
            if reset:
                balance = 0
            elif take:
                balance = net + trim
            clock(rows, dict(rst=reset, take=take, net=net % mod,
                             trim=trim % mod, limit=limit % (2 * mod)),
                  dict(total=balance % (2 * mod), up=int(not reset and last <= limit < balance),
                       down=int(not reset and last >= limit > balance)))
    return Case("ledger", dict(W=w), {}, dict(rst=1, take=1, net=w, trim=w, limit=w+1),
                dict(total=w+1, up=1, down=1), dict(history=w+1, rise_q=1, fall_q=1), rows)


def align(w, original=False):
    rows = []
    mod = 1 << w
    for i, (a, b, point) in enumerate(tuples((w, w, w), w <= 4)):
        pins = dict(anchor_a=a % mod, anchor_b=b % mod, probe=point % mod)
        if not i % 31:
            clock(rows, dict(rst=1, take=1, **pins), dict(chosen=0, tie=0))
        if i % 13 == 4:
            clock(rows, dict(rst=0, take=0, **pins), rows[-1]["expect"])
        first = abs(a - point)
        second = abs(b - point)
        chosen = a if original or first <= second else b
        same = a == b if original else first == second
        clock(rows, dict(rst=0, take=1, **pins), dict(chosen=chosen % mod, tie=int(same)))
    return Case("align_point", dict(W=w), {}, dict(rst=1, take=1, anchor_a=w, anchor_b=w, probe=w),
                dict(chosen=w, tie=1), dict(selected=w, equal_q=1), rows)


LEDGER = [ledger(w) for w in (3, 1, 5, 65, 129)]
ALIGN = [align(w) for w in (3, 1, 2, 4, 9, 65, 129)]
