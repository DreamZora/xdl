"""N3 independent, untiled reference for one batch of VALID cross-correlation."""
from dataclasses import dataclass
from fractions import Fraction
from hashlib import shake_256

BIAS = (128, -128, 127, -127, 0)


@dataclass(frozen=True)
class Case:
    name: str
    pixels: tuple[int, ...]      # NHWC, batch 1
    weights: tuple[int, ...]     # OHWI
    sums: tuple[int, ...]        # NHWC, prior to bias
    quantized: tuple[int, ...]   # NHWC


def quantize(value: int, channel: int) -> int:
    """Exact nearest-even rounding precedes saturation to signed INT8."""
    if not 0 <= channel < len(BIAS):
        raise ValueError(f"invalid output channel {channel}")
    scaled = Fraction((value + BIAS[channel]) * 3, 256)
    return min(127, max(-128, round(scaled)))


def convolve(name: str, pixels: tuple[int, ...], weights: tuple[int, ...]) -> Case:
    """Use spatial coordinates and exact integers, independent of the array layout."""
    for kind, values, size in (("pixels", pixels, 189), ("weights", weights, 135)):
        if len(values) != size or any(type(v) is not int or not -128 <= v <= 127 for v in values):
            raise ValueError(f"{kind} must contain {size} signed INT8 values")
    sums, outputs = [], []
    for y in range(5):
        for x in range(7):
            for n in range(5):
                total = 0
                for dy in range(3):
                    for dx in range(3):
                        for c in range(3):
                            pixel = ((y + dy) * 9 + x + dx) * 3 + c
                            weight = ((n * 3 + dy) * 3 + dx) * 3 + c
                            total += pixels[pixel] * weights[weight]
                sums.append(total)
                outputs.append(quantize(total, n))
    return Case(name, pixels, weights, tuple(sums), tuple(outputs))


def fixtures() -> list[Case]:
    # The fixed streams exercise both signs and both parities at half steps.
    pixels = (-128, 127) + tuple(b - 128 for b in shake_256(b"pixels-2067").digest(187))
    weights = (127, -128) + tuple(b % 33 - 16 for b in shake_256(b"filters-2067").digest(133))
    mixed = convolve("mixed", pixels, weights)

    # One nonzero coefficient per output at five distinct spatial taps.
    taps = ((0, 96), (26, -101), (7, 2), (18, -1), (14, -128))
    weights = tuple(gain if k == tap else 0 for tap, gain in taps for k in range(27))
    probe = convolve("probe", tuple(range(-94, 95)), weights)

    # Attain both full-precision extrema. The remaining channels exercise
    # rounding just below and at +127.5, and negative saturation.
    weights = (-128,) * 27 + (127,) * 27 + tuple(
        v for gain in (-84, 85, -85) for v in (0,) * 26 + (gain,)
    )
    limits = convolve("limits", (-128,) * 189, weights)
    return [mixed, probe, limits]
