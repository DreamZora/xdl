"""Pin-level reference functions use Python mathematical integers."""
from itertools import product
from random import Random

from .. import fft
from ..rv32.parts.oracle import alu_vectors, signed
from ..stage13.cases import Case


def arithmetic(width, a, b, extra):
    size = 1 << width
    limit = size // 2
    x, y = signed(a, width), signed(b, width)
    add, sub = a+b+extra, a-b-extra
    plus, minus = x+y+extra, x-y-extra

    def clamp(value):
        return max(-limit, min(value, limit-1)) % size

    return dict(sum=add % size, carry=int(add >= size), add_overflow=int(not -limit <= plus < limit),
                sum_u=min(add, size-1), sum_s=clamp(plus), difference=sub % size, borrow=int(sub < 0),
                sub_overflow=int(not -limit <= minus < limit), difference_u=max(0, sub),
                difference_s=clamp(minus), less=int(x < y), minimum=min(x, y) % size,
                maximum=max(x, y) % size, negative=int(x < 0), magnitude=abs(x))


def arithmetic_case(w):
    sign = 1 << (w-1)
    if w <= 4:
        values = product(range(2*sign), range(2*sign), (0, 1))
    else:
        points = (sign-1, 0, 1, sign, sign+1, 2*sign-2, 2*sign-1)
        rng = Random(4600+w)
        values = [*product(points, points, (0, 1)),
                  *((rng.getrandbits(w), rng.getrandbits(w), rng.getrandbits(1)) for _ in range(128))]
    rows = [(dict(a=a, b=b, extra=e), arithmetic(w, a, b, e)) for a, b, e in values]
    flags = {"carry", "add_overflow", "borrow", "sub_overflow", "less", "negative"}
    outputs = {name: 1 if name in flags else w for name in rows[0][1]}
    return Case("Arithmetic", dict(W=w), dict(a=w, b=w, extra=1), outputs, rows)


def shifts(w, n, x, amount, arithmetic):
    size = 1 << w
    value = signed(x, w) if arithmetic else x
    return dict(fixed_left=x * 2**n % size, fixed_right=value // 2**n % size,
                left=x * 2**amount % size, right=value // 2**amount % size)


def shift_case(w, n):
    count = w.bit_length()
    rng = Random(4610+w)
    sign = 1 << (w-1)
    choices = range(2**w) if w <= 8 else [
        0, 1, sign-1, sign, sign+1, 2*sign-1, *[rng.getrandbits(w) for _ in range(8)]]
    rows = [(dict(data_in=x, amount=k, arithmetic=s), shifts(w, n, x, k, s))
            for x, k, s in product(choices, range(2**count), (0, 1))]
    return Case("Shifts", dict(W=w, N=n), dict(data_in=w, amount=count, arithmetic=1),
                dict.fromkeys(rows[0][1], w), rows)


def cases():
    for w in (1, 3, 4, 8, 32, 65):
        yield arithmetic_case(w)
    for w, n in ((1, 1), (3, 3), (8, 2), (17, 9), (64, 64)):
        yield shift_case(w, n)
    outputs = dict(sum_s=8, difference_s=8, add_overflow=1, sub_overflow=1)
    rows = []
    for a, b in product(range(256), (0, 1, 127, 128, 255)):
        expected = arithmetic(8, a, b, 0)
        rows.append((dict(a=a, b=b), {key: expected[key] for key in outputs}))
    yield Case("Saturate", dict(W=8), dict(a=8, b=8), outputs, rows)
    yield Case("Alu32", {}, dict(a=32, b=32, op=4), dict(y=32), list(alu_vectors()))
    rows, _ = fft.suite()
    yield Case("Fft4", {}, dict(clk=1, **fft.INPUTS), fft.OUTPUTS, rows, 134)
