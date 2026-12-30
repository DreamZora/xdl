"""Public stimuli and integer contracts, independent of generated reduction order."""
from random import Random

WIDTHS = (1, 2, 5)


def pack(values, width):
    return sum((v % (1 << width)) << (i * width) for i, v in enumerate(values))


def energy(width, factor=3):
    """Peak three squared image residuals and weight the two edge samples."""
    half = 1 << (width - 1)
    g = 1 << (factor - 1)
    rng = Random(145)
    result = dict(peak=0, balance=0)
    for i in range(257):
        errors = [rng.randrange(-half, half) for _ in range(3)]
        gain = rng.randrange(-g, g)
        if i == 1:
            errors, gain = [0, 0, -half], -1
        elif i == 2:
            errors, gain = [-half] * 3, -g
        elif i == 3:
            errors, gain = [half - 1, -half, -half], 3
        pins = dict(rst=int(i % 127 == 0), sample=int(i % 5 != 4),
                    errors=pack(errors, width), gain=gain % (2 * g))
        row = dict(inputs=pins)
        if i:
            row['before'] = result
        if pins['rst']:
            result = dict(peak=0, balance=0)
        elif pins['sample']:
            result = dict(peak=max(value ** 2 for value in errors),
                          balance=((errors[0] + errors[2]) * gain) % (1 << (width + 1 + factor)))
        yield dict(row, expect=result)


def reserve(width, factor=3):
    """Grant a fan-out only when all downstream queues have enough slots."""
    rng = Random(2145)
    size = 1 << width
    result = dict(granted=0, transfer=0, room=0)
    for i in range(257):
        pairs = [rng.randrange(size) for _ in range(3)]
        payload, header, stride = rng.randrange(size), rng.randrange(size), rng.randrange(1 << factor)
        if i == 1:
            pairs, payload, header, stride = [0] * 3, 0, 1, 1
        elif i == 2:
            pairs, payload, header, stride = [size - 1] * 3, size - 1, size - 1, (1 << factor) - 1
        elif i == 3:
            pairs, payload, header, stride = [size - 1, size - 1, 0], 1, 0, 4
        pins = dict(rst=int(i % 127 == 0), issue=int(i % 5 != 4), pairs=pack(pairs, width),
                    payload=payload, header=header, stride=stride)
        row = dict(inputs=pins)
        if i:
            row['before'] = result
        if pins['rst']:
            result = dict(granted=0, transfer=0, room=0)
        else:
            length = payload + header
            accepted = pins['issue'] and all(length <= 2 * free for free in pairs)
            result = dict(granted=int(accepted), transfer=length * stride if accepted else 0,
                          room=2 * min(pairs))
        yield dict(row, expect=result)


def cases():
    for width in WIDTHS:
        yield ('energy', width, dict(clk=1, rst=1, sample=1, errors=3 * width, gain=3),
               dict(peak=2 * width, balance=width + 4), list(energy(width)))
        yield ('reserve', width, dict(clk=1, rst=1, issue=1, pairs=3 * width,
                                    payload=width, header=width, stride=3),
               dict(granted=1, transfer=width + 4, room=width + 1), list(reserve(width)))
