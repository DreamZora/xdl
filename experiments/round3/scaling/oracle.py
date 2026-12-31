"""Exact rational rounding and a bit-mask model, without decoding any Xumi."""
from fractions import Fraction

from . import ports

HEAD = (-128, -3, 1, 127, -128, -2, 2, 127, 126, 127)


def sequence(quick):
    yield 1, 1, 127
    for x in HEAD:
        yield 0, 1, x
    for until in (8, 9):
        for i in range(until):
            yield 0, 1, -i
        yield 0, 0, 127
        yield 1, 1, -128
    for j, x in enumerate(HEAD if quick else range(-128, 128)):
        for phase in range(10):
            if (j + 3*phase) % 13 == 2:
                yield 0, 0, -1-x
            yield 0, 1, x
    for i in range(18):
        yield 0, 0, i


def scale(phase, sample):
    x = sample if sample < 128 else sample - 256
    k, bias = ((1, -3), (3, 0), (4, 2))[phase//4]
    n = k*x + bias
    rounded = round(Fraction(n, 4))
    return n, rounded, max(-128, min(127, rounded))


def strip(width, quick):
    clear = dict.fromkeys(ports(width, False).outputs, 0)
    state = None
    for rst, active, x in sequence(quick):
        pins = dict(rst=rst, advance_in=active, sample=x % 256)
        before = state
        if rst:
            state = clear.copy()
        elif active:
            p, addr = state["position"], state["cursor"]
            num, nearest, code = scale(p, pins["sample"])
            state = dict(sent=1, last=int(p == 9), position=(p+1)%10,
                         cursor=(addr+5) % (2**width), slot=addr, numerator=num % 2048,
                         nearest=nearest % 512, code=code % 256)
        else:
            state = state | dict(sent=0, last=0)
        yield dict(inputs=pins, before=before, after=state)


def logged(quick):
    bits = {k: (1 << w)-1 for k, w in ports(4, True).outputs.items()}
    cells = [(0, 0)] * 16
    state = None
    for cycle, row in enumerate(strip(4, quick), 1):
        prev, cur = row["before"], row["after"]
        mask = 15 if cycle == 3 else (255, 170, 85, 0, 129)[cycle%5]
        peek = 0 if cycle <= 5 else (cycle-6) % 16
        pins = row["inputs"] | dict(mask=mask, peek=peek)
        before = state
        if pins["rst"]:
            known, value = 255, 0
        else:
            known, value = cells[peek]
            if prev["sent"]:
                addr = prev["slot"]
                k, v = cells[addr]
                cells[addr] = (k | mask, (v & ~mask) | (prev["code"] & mask))
        state = {k: dict(value=cur[src], known=bits[k]) for k, src in
                 (("pending", "sent"), ("location", "slot"), ("data", "code"))}
        state["history"] = dict(value=value, known=known)
        yield dict(inputs=pins, before=before, after=state)


# Each mutation must be accepted and actually produce the prescribed first difference.
FAULTS = {
    "unsigned": ("bit_at(sample, 7)", "bit_at(sample, 7) & 0", (2, "numerator", 1917, 125)),
    "upward": ("(bit_at(n, 0) | bit_at(base, 0))", "1", (3, "nearest", 510, 511)),
    "clamp": ("addr +% stride", "addr > 10 ? 15 : addr +% stride", (5, "cursor", 4, 15)),
    "truncate": ("rounded == 128 ? 127 : ", "", (11, "code", 127, 128)),
}
LOG_FAULTS = {
    "lost": ("pipe.sent, mask)", "pipe.sent, mask & 247)", ("xxxx1111", "xxxxx111")),
    # Follow-up control: keep the lane writable outside the failing condition.
    "conditional_lost": ("pipe.sent, mask)", "pipe.sent, peek == 0 ? mask & 247 : mask)",
                         ("xxxx1111", "xxxxx111")),
    "changed": ("pipe.code, pipe.sent", "pipe.code ^ 1, pipe.sent", ("xxxx1111", "xxxx1110")),
}
