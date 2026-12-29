"""References use sets of numbered lines, and integer values of signed samples."""

from itertools import product

from experiments.constant_math.hold.fixtures import Case, clock


HOLD_WIDTHS = (1, 3, 4, 7, 17, 33)
EDIT_WIDTHS = (1, 2, 5, 8, 13, 21)
FAULTS = ("masked_count", "wrong_zone", "unsigned", "exclusive")


def indices(width, word):
    return {i for i in range(width) if word & (1 << i)}


def masks(width):
    full = (1 << width) - 1
    if width <= 3:
        yield from product(range(full + 1), repeat=3)
        return
    stripes = sum(1 << i for i in range(0, width, 2))
    yield from product((0, full, stripes, full ^ stripes), repeat=3)
    for i in range(width):
        bit = 1 << i
        yield bit, 0, full
        yield full, bit, full
        yield 0, bit | 1, bit
        yield bit, 0, full ^ bit
        yield bit | (1 << (width - 1)), 0, full


def frames(width):
    half = 1 << (width - 1)
    samples = (0, -half, half - 1, -1, half // 2, -half // 2)
    for n, (a, b, c) in enumerate(masks(width)):
        yield a, b, c, samples[n % len(samples)]
    for value in range(-half, half) if width <= 8 else samples:
        yield 2 * half - 1, 0, 2 * half - 1, value


def capture(rows, n, inputs, result):
    if n % 29 == 0:
        clock(rows, dict(rst=1, take=1, **inputs), dict.fromkeys(result, 0))
    if n % 5 == 2:
        clock(rows, dict(rst=0, take=0, **inputs), rows[-1]["expect"])
    clock(rows, dict(rst=0, take=1, **inputs), result)


def scan(w, fault=None):
    rows = []
    for n, (now, prior, zone, value) in enumerate(frames(w)):
        raw = value % (1 << w)
        delta = indices(w, now) ^ indices(w, prior)
        active = delta & indices(w, prior if fault == "wrong_zone" else zone)
        amplitude = raw if fault == "unsigned" else abs(value)
        for j, threshold in enumerate((abs(value), abs(value) + 1, 0)):
            if threshold >= 1 << w:
                continue
            pins = dict(now=now, prior=prior, zone=zone, error_in=raw, threshold=threshold)
            over = amplitude > threshold if fault == "exclusive" else amplitude >= threshold
            result = dict(changed=len(active if fault == "masked_count" else delta),
                          first=min(active, default=0), present=int(bool(active)),
                          amplitude=amplitude, alarm=int(bool(active) and over))
            capture(rows, n * 3 + j, pins, result)
    return Case("scan", dict(W=w), {},
                dict(rst=1, take=1, now=w, prior=w, zone=w, error_in=w, threshold=w),
                dict(changed=w.bit_length(), first=max(1, (w-1).bit_length()),
                     present=1, amplitude=w, alarm=1), {}, rows)


def dispatch(w):
    rows = []
    count_width = w.bit_length()
    index_width = max(1, (w - 1).bit_length())
    for n, (offers, busy, allowed, value) in enumerate(frames(w)):
        enabled = (indices(w, offers) - indices(w, busy)) & indices(w, allowed)
        count = len(enabled)
        winner = min(enabled, default=0)
        for j, (reported, claimed) in enumerate(((count, winner), (count ^ 1, winner),
                                                 (count, winner ^ 1))):
            pins = dict(offers=offers, busy=busy, allowed=allowed, skew=value % (1 << w),
                        reported=reported, claimed=claimed)
            result = dict(available=count, route=winner, distance=abs(value),
                          confirmed=int(bool(enabled) and j == 0))
            capture(rows, n * 3 + j, pins, result)
    return Case("dispatch", dict(W=w), {},
                dict(rst=1, take=1, offers=w, busy=w, allowed=w, skew=w,
                     reported=count_width, claimed=index_width),
                dict(available=count_width, route=index_width, distance=w, confirmed=1), {}, rows)
