"""Recompute per-tensor digests and the signed interval proof for N3."""
from fractions import Fraction
from hashlib import sha256

from . import BIAS, fixtures


def interval(lo, hi):
    return dict(min=lo, max=hi, signed_bits=1 + max((-lo - 1).bit_length(), hi.bit_length()))


def bounds():
    # Four endpoints give the exact product bounds. Each sum has at most k
    # terms, and a repeated endpoint pair realizes either extreme.
    products = [x * w for x in (-128, 127) for w in (-128, 127)]
    lo, hi = min(products), max(products)
    prefix = {str(k): interval(k * lo, k * hi) for k in (3, 4, 8, 12, 16, 20, 24, 27)}
    a, b = 27 * lo + min(BIAS), 27 * hi + max(BIAS)
    rounded = [round(Fraction(x * 3, 256)) for x in (a, b)]
    return dict(product=interval(lo, hi), dot=prefix, biased=interval(a, b),
                numerator=interval(a * 3, b * 3), rounded=interval(*rounded),
                clipped=interval(-128, 127))


def digest(values, width):
    raw = b"".join(v.to_bytes(width, "little", signed=True) for v in values)
    return dict(bytes=len(raw), sha256=sha256(raw).hexdigest(), min=min(values), max=max(values))


def report():
    cases = {}
    for case in fixtures():
        numerators = [(v + BIAS[i % 5]) * 3 for i, v in enumerate(case.sums)]
        rounded = [round(Fraction(v, 256)) for v in numerators]
        cases[case.name] = dict(
            pixels=digest(case.pixels, 1), weights=digest(case.weights, 1),
            sums=digest(case.sums, 4), quantized=digest(case.quantized, 1),
            half_steps=sum(v % 256 == 128 for v in numerators),
            clipped_low=sum(v < -128 for v in rounded), clipped_high=sum(v > 127 for v in rounded),
        )
    return dict(bias=list(BIAS), scale=[3, 256], bounds=bounds(), cases=cases)
