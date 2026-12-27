"""Unbounded integer product oracle plus independent temporal oracles."""

from itertools import product
from random import Random

from ..baselines import fir
from ..mac import oracle as mac
from ..stage13.cases import Case


def patterns(width):
    edge = 1 << (width - 1)
    even = sum(1 << i for i in range(0, width, 2))
    return sorted({0, 1, edge-1, edge, 2*edge-1, even, 2*edge-1-even})


def operands(a, b):
    if max(a, b) <= 5:
        yield from product(range(1 << a), range(1 << b))
        return
    yield from product(patterns(a), patterns(b))
    rng = Random(460800 + 100*a + b)
    for _ in range(12):
        yield rng.getrandbits(a), rng.getrandbits(b)


def products(a, b):
    def signed(x, width):
        return x - (1 << width) if x >> (width-1) else x

    rows = []
    for x, y in operands(a, b):
        full = signed(x, a) * signed(y, b)
        rows.append((dict(a=x, b=y), dict(unsigned_full=x*y, signed_full=full % (1 << (a+b)))))
    return Case("Products", dict(A=a, B=b), dict(a=a, b=b),
                dict(unsigned_full=a+b, signed_full=a+b), rows)


def applications():
    # No before assertion for the first edge of synchronous reset.
    rows = [(pins, after, before if before is not None else dict.fromkeys(mac.OUTPUTS, 0))
            for pins, before, after in mac.chain()]
    yield Case("Mac2", {}, dict(clk=1, **mac.INPUTS), mac.OUTPUTS, rows, 96)
    rows, _ = fir.suite()
    yield Case("Fir5", {}, dict(clk=1, **fir.INPUTS), fir.OUTPUTS, rows, 52)


def cases():
    for w in (65, 64, 32, 17, 8):
        yield products(w, w)
    for a, b in [(1, 65), (65, 1), (8, 17), (17, 8)]:
        yield products(a, b)
    yield from applications()
    for a, b in product(range(1, 6), repeat=2):
        yield products(a, b)
