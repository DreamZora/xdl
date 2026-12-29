"""Two's-complement limit controller; derive pins from mathematical integers."""
from itertools import product
from random import Random

WIDTHS = ((3, 2), (1, 1), (1, 2), (3, 1), (8, 5), (64, 1), (2, 127))


def ports(a, b):
    width = a + b
    return (dict(reading=a, gain=b, minimum=width, maximum=width),
            dict(raw=width, command=width, code=width, clipped=1, fault=1))


def inputs(a, b):
    def values(width):
        half = 1 << (width - 1)
        if a + b <= 4:
            return range(-half, half)
        return sorted({-half, -1, 0, half - 1})

    widths, _ = ports(a, b)
    yield from product(*(values(width) for width in widths.values()))
    if a + b > 4:
        rng = Random(9500 + a + b)
        for _ in range(256):
            yield tuple(rng.getrandbits(w) - (1 << (w - 1)) for w in widths.values())


def vectors(a, b, original=False):
    widths, _ = ports(a, b)
    modulus = 1 << (a + b)
    for x, y, lo, hi in inputs(a, b):
        pins = {name: value % (1 << width)
                for (name, width), value in zip(widths.items(), (x, y, lo, hi), strict=True)}
        full = x * y
        fault = not original and lo > hi
        limited = full if original else min(hi, max(lo, full))
        command = 0 if fault else limited % modulus
        expected = dict(raw=full % modulus, command=command, code=command,
                        clipped=int(not fault and limited != full), fault=int(fault))
        yield dict(inputs=pins, expect=expected)
