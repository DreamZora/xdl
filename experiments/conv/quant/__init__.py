"""Independent N3 postprocessing vectors and exact first differences."""
from fractions import Fraction

BIAS = (128, -128, 127, -127, 0, 0, 0, 0)
MAX33 = (2**32 - 1) // 3

# Each pair straddles a boundary, with its first element still safe.
# Use lane 4 (bias zero) so that all inputs are representable.
FAULTS = {
    "narrow": ("let base = slice(scaled, 33, 8)",
               "let base = cat(bit_at(scaled, 32), slice(scaled, 32, 8))",
               (MAX33, MAX33 + 1), -128),
    "half_up": ("half & (sticky | bit_at(base, 0))", "half", (-129, -128), -1),
    "wrap": ("high_clip ? 127 : low_clip ? 128 : slice(rounded, 7, 0)",
             "slice(rounded, 7, 0)", (10879, 10880), -128),
}


def quantize(value, lane):
    nearest = round(Fraction((value + BIAS[lane]) * 3, 256))
    return min(127, max(-128, nearest))


def inputs():
    """Surround every output transition and exercise all remainder patterns."""
    adjusted = set(range(-512, 513))
    for q in range(-130, 129):
        crossing = (256*q + 128) // 3
        adjusted.update((crossing-1, crossing, crossing+1))
    for x in (MAX33, -MAX33):
        adjusted.update((x-1, x, x+1))
    for lane, bias in enumerate(BIAS):
        for value in sorted({x-bias for x in adjusted} | {-2**31, 2**31-1}):
            yield value, lane
