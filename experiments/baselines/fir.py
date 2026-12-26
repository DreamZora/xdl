"""Independent integer convolution for five signed Q1.7 taps."""
from fractions import Fraction
from random import Random

SEED = 20261227
COEFFICIENTS = (111, -101, 89, -77, 65)  # newest accepted byte first
SOURCES = ("examples/dsp/Fir5.xdl", "examples/mac/Mul8.xdl")
INPUTS = dict(rst=1, clear=1, valid_in=1, data_in=8)
OUTPUTS = dict(acc=19, data_out=8, valid_out=1)
GRAPH = {"Fir5": {f"m{i}": "Mul8" for i in range(5)}, "Mul8": {}}


def quantize(total):
    # Python rounds exact fractions to nearest with ties to even.
    return max(-128, min(127, round(Fraction(total, 128))))


def stimuli():
    def pins(value, valid=1, clear=0, rst=0):
        return dict(rst=rst, clear=clear, valid_in=valid, data_in=value % 256)

    yield pins(-128, clear=1, rst=1)
    # Half scale gives both signs and both parities of exact half-way cases.
    yield pins(64)
    yield pins(-87, valid=0)
    for _ in range(5):
        yield pins(0)
    # Five mixed signs hit the true extrema for this coefficient order.
    for sample in (127, -128, 127, -128, 127, -128):
        yield pins(sample)
    yield pins(22, clear=1)
    yield pins(0)
    yield pins(-64)
    yield pins(77, valid=0, clear=1)
    yield pins(0)
    yield pins(-128)
    yield pins(21, rst=1)
    yield pins(0)
    # Sweep all possible input codes and then flush the delay line with zeros.
    for sample in range(-128, 128):
        yield pins(sample)
    for _ in range(5):
        yield pins(0)
    rng = Random(SEED)
    for i in range(512):
        yield pins(rng.randrange(-128, 128), int(rng.randrange(5) != 0),
                   int(i in (91, 333)), int(i in (76, 460)))


def suite():
    accepted = []
    totals = []
    rows = []
    previous = dict.fromkeys(OUTPUTS, 0)
    for p in stimuli():
        if p["rst"] or p["clear"]:
            accepted.clear()
            after = dict.fromkeys(OUTPUTS, 0)
        elif p["valid_in"]:
            accepted.append((p["data_in"] ^ 128) - 128)
            # Missing history is zero. Never advance the window on an idle cycle.
            total = sum(c*x for c, x in zip(COEFFICIENTS, reversed(accepted)))
            totals.append(total)
            after = dict(acc=total % (1 << 19), data_out=quantize(total) % 256, valid_out=1)
        else:
            after = dict(previous, valid_out=0)
        rows.append((p, after, previous))
        previous = after
    details = dict(coefficients=list(COEFFICIENTS), accepted=len(totals),
                   paused=sum(not (p["rst"] or p["clear"] or p["valid_in"]) for p, _, _ in rows),
                   clears=sum(p["clear"] and not p["rst"] for p, _, _ in rows),
                   resets=sum(p["rst"] for p, _, _ in rows),
                   minimum=min(totals), maximum=max(totals),
                   ties=sum(t % 128 == 64 for t in totals),
                   saturated=sum(not -128 <= round(Fraction(t, 128)) <= 127 for t in totals))
    return rows, details
