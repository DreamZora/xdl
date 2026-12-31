"""Independent four-point integer DFT and per-transaction pipeline reference."""
from collections import Counter
from fractions import Fraction
from random import Random

from ..example_history import ROOT as HISTORY

SEED = 20261227
SOURCES = tuple(HISTORY / "examples/fft" / f"{name}.xdl" for name in ("Fft4", "Butterfly8", "Narrow8"))
GRAPH = {
    "Fft4": dict.fromkeys(("er", "ei", "orr", "oi", "sr", "si", "rr", "ri"), "Butterfly8"),
    "Butterfly8": dict.fromkeys(("add_lane", "sub_lane"), "Narrow8"),
    "Narrow8": {},
}
INPUTS = dict(rst=1, valid_in=1, in_frame=64, scale=2)
OUTPUTS = dict(valid_out=1, spectrum=64, clip0=1, clip1=1)
ROOTS = ((1, 0), (0, -1), (-1, 0), (0, 1))

# First differences in unsigned pin representation, declared in README.md.
ONES = 0x0001000100010001
FAULTS = {
    "truncate": ("Narrow8.xdl", "half ? nearest", "half ? floor_half",
                 (3, "after", "spectrum", 2*ONES, ONES)),
    "reverse": ("Fft4.xdl", "let y1 = cat(ri.minus, rr.plus)\n        let y3 = cat(ri.plus, rr.minus)",
                "let y3 = cat(ri.minus, rr.plus)\n        let y1 = cat(ri.plus, rr.minus)",
                (4, "after", "spectrum", 0x020000FEFE000002, 0xFE0000FE02000002)),
    "wrap": ("Narrow8.xdl", "overflow ? (negative ? 128 : 127) : slice(rounded, 7, 0)",
             "slice(rounded, 7, 0)", (5, "after", "spectrum", 0x007F0000007F0000, 0x0080000000800000)),
    "early_valid": ("Fft4.xdl", "next valid = pending", "next valid = valid_in",
                    (2, "after", "valid_out", 0, 1)),
    "wrong_scale": ("Fft4.xdl", "let half1 = second_half", "let half1 = bit_at(scale, 1)",
                    (3, "after", "spectrum", 2*ONES, ONES)),
}


def pack(samples):
    if len(samples) != 4 or any(len(z) != 2 or not all(-128 <= x <= 127 for x in z) for z in samples):
        raise ValueError("expected four signed byte pairs")
    return int.from_bytes(bytes(x % 256 for z in samples for x in z), "little")


def unpack(word):
    raw = [(x ^ 128) - 128 for x in word.to_bytes(8, "little")]
    return list(zip(raw[::2], raw[1::2]))


def rotate(z, power):
    (a, b), (c, d) = z, ROOTS[power % 4]
    return a*c - b*d, a*d + b*c


def dft(samples):
    """Direct sum using powers of exp(-j*pi/2), with no butterfly wiring."""
    if len(samples) not in (2, 4):
        raise ValueError("unsupported length")
    return [tuple(map(sum, zip(*(rotate(z, n*k*4//len(samples)) for n, z in enumerate(samples)))))
            for k in range(len(samples))]


def quantize(x, halve):
    rounded = round(Fraction(x, 2 if halve else 1))
    return min(127, max(-128, rounded))


def transform(samples, scale, coverage=None):
    """Quantize the length-two DFTs *before* applying the odd branch phase."""
    clipped = [0, 0]
    exact = True

    def narrow(values, stage):
        nonlocal exact
        halve = (scale >> stage) & 1

        def convert(x):
            nonlocal exact
            y = quantize(x, halve)
            rounded = round(Fraction(x, 1 + halve))
            clipped[stage] |= int(y != rounded)
            exact &= y * (1 + halve) == x
            if coverage is not None:
                coverage[stage][halve, x] += 1
            return y
        return [tuple(map(convert, z)) for z in values]

    partial = narrow(dft(samples[::2]) + dft(samples[1::2]), 0)
    full = []
    for k in range(4):
        even = partial[k % 2]
        odd = rotate(partial[2 + k % 2], k)
        full.append((even[0] + odd[0], even[1] + odd[1]))
    result = narrow(full, 1)
    if exact:
        factor = 1 << scale.bit_count()
        if [(a*factor, b*factor) for a, b in result] != dft(samples):
            raise ValueError("inconsistent with direct DFT")
    return dict(valid_out=1, spectrum=pack(result), clip0=clipped[0], clip1=clipped[1]), exact


def stimuli():
    def pins(scale=0, values=(), *, valid=1, rst=0):
        frame = list(values) + [(0, 0)] * (4-len(values))
        return dict(rst=rst, valid_in=valid, in_frame=pack(frame), scale=scale)

    yield pins(3, [(-128, 127)]*4, rst=1)
    yield pins(1, [(3, 0)])
    yield pins(2, [(0, 0), (4, 0)])
    yield pins(1, [(127, 0), (0, 0), (-128, 0)])
    yield pins(0, [(127, 127)]*4)
    yield pins(3, [(-128, -128)]*4, valid=0)
    yield pins(0, [(127, 127)]*4)
    yield pins(0, [(3, 4)], rst=1)
    for scale in range(4):
        for position in range(4):
            for quadrature in ((4, 0), (0, 4), (-4, 0), (0, -4)):
                yield pins(scale, [(0, 0)]*position + [quadrature])
    # Sweep both arithmetic stages across every reachable pre-narrowing code.
    for half in (0, 1):
        for x in range(-128, 128):
            yield pins(half, [(-128, 127), (0, 0), (x, x)])
            yield pins(2*half, [(-128, 127), (x, x)])
    rng = Random(SEED)
    for i in range(512):
        frame = [(rng.randrange(-128, 128), rng.randrange(-128, 128)) for _ in range(4)]
        yield pins(rng.randrange(4), frame, valid=int(i % 7 != 2), rst=int(i in (87, 332)))
    yield pins(valid=0)
    yield pins(valid=0)


def suite():
    rows = []
    idle = dict.fromkeys(OUTPUTS, 0)
    coverage = (Counter(), Counter())
    pending = previous = idle
    flushed = exact = 0
    accepted = [0] * 4
    for pins in stimuli():
        if pins["rst"]:
            flushed += pending["valid_out"]
            pending = after = idle
        else:
            after = pending
            pending = idle
            if pins["valid_in"]:
                accepted[pins["scale"]] += 1
                pending, lossless = transform(unpack(pins["in_frame"]), pins["scale"], coverage)
                exact += lossless
        rows.append((pins, after, previous))
        previous = after

    stages = []
    for stage in coverage:
        if set(stage) != {(half, x) for half in (0, 1) for x in range(-256, 256)}:
            raise ValueError("missing signed input or scaling mode")
        stages.append(dict(codes_per_mode=512, positive_ties=sum(stage[1, x] for x in range(1, 256, 2)),
                           negative_ties=sum(stage[1, x] for x in range(-255, 0, 2)),
                           scaled_positive_overflow=stage[1, 255]))
    emitted = sum(out["valid_out"] for _, out, _ in rows)
    if emitted + flushed != sum(accepted) or not flushed or not exact:
        raise ValueError("accounting or coverage mismatch")
    return rows, dict(accepted_by_scale=accepted, direct_dft_checks=exact,
                      emitted=emitted, flushed=flushed, stages=stages)
