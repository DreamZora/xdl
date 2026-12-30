"""Evaluate movement from the sequence of admitted readings, independent of the HDL."""
from random import Random

CONFIGS = [(6, 1), (6, 2), (1, 1), (3, 2), (9, 1), (17, 2)]


def traffic(w):
    high = (1 << w) - 1
    # rst, clear, take, sample, bound
    yield 1, 0, 1, high, high
    yield 0, 0, 1, high // 2, 1
    yield 0, 0, 1, high, high
    yield 0, 0, 1, 0, high // 2
    yield 0, 0, 0, high, 1
    yield 0, 1, 0, high, high
    yield 0, 1, 1, high, 1
    yield 0, 0, 1, 1, 1
    yield 1, 1, 1, high, high
    rng = Random(15800 + w)
    for n in range(128):
        yield int(n % 43 == 10), int(n % 11 == 8), rng.getrandbits(1), rng.getrandbits(w), rng.getrandbits(w)


def observe(values, mode, bound, upgraded):
    jumps = [b - a for a, b in zip(values, values[1:])]
    peak = max([0, *map(abs, jumps)]) if mode == 1 else max([0, *jumps])
    gauge = peak
    if upgraded:
        gauge = abs(peak - bound) if mode == 1 else max(0, peak - bound)
    return dict(reading=values[-1], peak=peak, alarm=int(peak > bound),
                odd=peak.bit_count() % 2, gauge=gauge)


def rows(w, mode, upgraded):
    sequence = [0]
    for index, (rst, clear, take, sample, bound) in enumerate(traffic(w)):
        item = dict(inputs=dict(rst=rst, clear=clear, take=take, sample=sample, bound=bound))
        if index:
            item["before"] = observe(sequence, mode, bound, upgraded)
        if rst or clear:
            sequence = [0]
        elif take:
            sequence.append(sample)
        yield dict(item, expect=observe(sequence, mode, bound, upgraded))
