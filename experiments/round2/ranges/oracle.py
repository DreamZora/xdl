"""Cross-check point ranges against independent host specifications and Xumi ports."""
from fractions import Fraction
from itertools import islice, product

from ...baselines import fixed
from ...conv import quant
from ...conv.reference import fixtures
from .analyze import Cone
from .trials import addresses, cones, point


def exact(cone, pins, expected):
    actual = cone.evaluate(pins)
    if actual != (expected, expected):
        raise ValueError(f"{cone.site} {pins}: expected {expected}, got {actual}")


def quant_rows(scale, rounded, quick):
    probes = list(quant.inputs())
    if quick:
        probes = [(x, 4) for x in (-129, -128, 10879, 10880, 1431655765, 1431655766)]
    # Keep duplicates. Every original spatial result has its own observation.
    probes.extend((value, i % 5) for case in fixtures() for i, value in enumerate(case.sums))
    for x, lane in probes:
        numerator = (x + quant.BIAS[lane]) * 3
        inputs = point(value=x, lane=lane)
        exact(scale, inputs, numerator)
        exact(rounded, inputs, round(Fraction(numerator, 256)))
        yield dict(value=x & 0xffffffff, lane=lane), dict(q=quant.quantize(x, lane) & 255)


def counter_rows(count):
    yield dict(rst=1, clear=0, enable=0), dict(value=0)
    state = 0
    for clear, enable in [(0, 1)] * 17 + [(0, 0), (1, 1)]:
        pins = dict(clear=clear, enable=enable)
        total = 0 if clear else state + enable
        exact(count, point(count=state, **pins), total)
        state = total % 16
        yield dict(rst=0, **pins), dict(value=state)


def writeback_rows(addr):
    """Use output coordinates for the reference, then serialize actual tile order."""
    for expected, pins in enumerate(addresses()):
        exact(addr, pins, expected)
    def step(publish=0, ready=0, reset=0):
        return dict(rst=reset, publish=publish, tile=0, ready_out=ready)

    empty = dict(valid_out=0, out_addr=0, finished=0, last=0)
    yield step(reset=1), empty
    for row, col in product(range(0, 35, 4), (0, 4)):
        for i, address in enumerate(5*m+n for m in range(row, min(35, row+4))
                                    for n in range(col, min(5, col+4))):
            expected = dict(valid_out=1, out_addr=address, finished=0, last=int(address == 174))
            yield step(publish=int(i == 0), ready=int(i > 0)), expected
            if i == 0:
                yield step(), expected
        yield step(ready=1), dict(empty, finished=int(row == 32 and col == 4))


def compare(graphs, quick):
    scale, rounded, nearest, count, addr = cones(graphs)
    values = (-65536, -192, -64, 64, 192, 65471, 65472, 65535) if quick else range(-65536, 65536)
    for value in values:
        exact(nearest, point(wide=value), fixed.rounded(value))
    pipe = fixed.frames()
    return len(values), {
        "Quant": list(quant_rows(scale, rounded, quick)),
        "FixedPipe": [(i, a) for i, a, _ in (islice(pipe, 64) if quick else pipe)],
        "Counter": list(counter_rows(count)),
        "Writeback": list(writeback_rows(addr)),
    }


def interpretation(graph):
    """Check explicit sign extension and two wrong host-side interpretations."""
    wide = Cone(graph, "wide", True)
    probes = (0, -128)  # zero agrees, then lane 4 is exactly -1.5
    trials = []
    for x in probes:
        exact(wide, point(value=x), x)
        correct = quant.quantize(x, 4)
        unsigned = quant.quantize(x & 0xffffffff, 4)
        half_up = (x*3 + 128) // 256
        trials.append(dict(x=x, expected=correct, zero_extend=unsigned, half_up=half_up))
    if [(p["expected"], p["zero_extend"], p["half_up"]) for p in trials] != [(0, 0, 0), (-2, 127, -1)]:
        raise ValueError("wrong host interpretation did not diverge at the first negative half")
    return dict(site=wide.site, observations=trials)
