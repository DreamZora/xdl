"""Integer model fixed before candidate disclosure. Pins are unsigned bit patterns."""
from random import Random

METERS = ((3, 5, 3), (1, 1, 1), (5, 7, 4), (3, 65, 2))
WINDOWS = ((3, 4), (1, 1), (6, 9), (2, 65))


def unpack(word, i, w):
    return (word >> (i * w)) % (1 << w)


def signed(value, width):
    return value - (1 << width) if value >= (1 << (width - 1)) else value


def pack(items, width):
    return sum((x % (1 << width)) << (i * width) for i, x in enumerate(items))


def meters(n=3, w=5, g=3):
    bits = w + g
    acc = bits + (n - 1).bit_length()
    inputs = dict(raw=n*w, gain=n*g, active=n)
    outputs = dict(flow=n*bits, drop=n*bits, total=acc, pressure=acc, flow_low=w, drop_low=w)
    rng = Random(14501)
    last = (1 << n) - 1
    masks = [last, 1, 0, last, 1 << (n-1)] + [i % (last + 1) for i in range(256)]
    rows = []
    for step, mask in enumerate(masks):
        a = [rng.getrandbits(w) for _ in range(n)]
        b = [rng.getrandbits(g) for _ in range(n)]
        if step < 3:
            a, b = [(1 << w)-1] * n, [(1 << g)-1] * n
        if step == 3:
            a, b = [1 << (w-1)] * n, [1] * n
        if step == 4:
            a, b = [0] * (n-1) + [1], [1 << (g-1)] * n
        flow = [x*y for x, y in zip(a, b)]
        drop = [signed(x, w)*signed(y, g) for x, y in zip(a, b)]
        def selected(products):
            return sum(x for i, x in enumerate(products) if mask & (1 << i))
        total, pressure = selected(flow), selected(drop)
        expect = dict(flow=pack(flow, bits), drop=pack(drop, bits), total=total,
                      pressure=pressure % (1 << acc), flow_low=total % (1 << w),
                      drop_low=pressure % (1 << w))
        pins = dict(raw=pack(a, w), gain=pack(b, g), active=mask)
        rows.append(dict(inputs=pins, expect=expect))
    return inputs, outputs, rows


def window(n=3, w=4, *, public=False, corrected=True):
    inputs = dict(left=n*w, right=n*w, repair=n*w, bad=n)
    acc = w + 1 + (n - 1).bit_length()
    outputs = dict(pair_u=n*(w+1), pair_s=n*(w+1), total_u=acc, total_s=acc)
    rng = Random(14502)
    last = (1 << n)-1
    cases = [(0, 0, 0, 0), (1, 1, (1 << w)-1, 1), (last, last, 0, last)]
    if not public:
        full = (1 << (n*w))-1
        cases += [(full, 0, full, last), (full, full, 0, 0),
                  (0, full, 1 << (n*w-1), 1 << (n-1))]
        cases += [(rng.getrandbits(n*w), rng.getrandbits(n*w), rng.getrandbits(n*w),
                   i % (last + 1)) for i in range(256)]
    rows = []
    for a, b, r, flags in cases:
        unsigned, twos = [], []
        for i in range(n):
            x = unpack(a, i, w)
            y = unpack(r if corrected and flags & (1 << i) else b, i, w)
            unsigned.append(x+y)
            twos.append(signed(x, w)+signed(y, w))
        rows.append(dict(inputs=dict(left=a, right=b, repair=r, bad=flags),
                         expect=dict(pair_u=pack(unsigned, w+1), pair_s=pack(twos, w+1),
                                     total_u=sum(unsigned), total_s=sum(twos) % (1 << acc))))
    return inputs, outputs, rows
