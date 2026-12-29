"""Reference arithmetic uses mathematical integers and bit positions."""
from itertools import product
from random import Random


def signed(x, w):
    return x if x < 1 << (w - 1) else x - (1 << w)


def row_address(A, B):
    w = A + B
    m = 1 << w
    h = m // 2

    def expected(row, stride, base, extra):
        off = row * stride
        plus, minus = base + off + extra, base - off - extra
        up = signed(base, w) + signed(off, w) + extra
        down = signed(base, w) - signed(off, w) - extra
        return dict(offset=off, forward=plus % m, carry=int(plus >= m),
                    plus_over=int(not -h <= up < h), plus_limit=min(m-1, plus),
                    plus_sat=min(h-1, max(-h, up)) % m, budget=minus % m,
                    borrow=int(minus < 0), minus_over=int(not -h <= down < h),
                    minus_limit=max(minus, 0), minus_sat=min(h-1, max(-h, down)) % m)

    return dict(row=A, stride=B, base=w, extra=1), expected


def filter_pair(A, B, N):
    w = A + B

    def expected(a, b, coeff):
        x, y = signed(a, A), signed(b, A)
        z = min(x, y)
        v = z * signed(coeff, B)
        return dict(from_a=int(x < y), lower=z % (1 << A), upper=max(x, y) % (1 << A),
                    negative=int(z < 0), amplitude=abs(z), full=v % (1 << w),
                    coarse=(v // 2**N) % (1 << w), boosted=(v * 2**N) % (1 << w))

    return dict(a=A, b=A, coeff=B), expected


def field_patch(W, N, K):
    def expected(value, distance, signed_mode, patch):
        def at(i):
            return (value >> i) & 1

        def collect(n, mapping):
            return sum(mapping(i) << i for i in range(n))

        def shifted(d):
            left = collect(W, lambda i: at(i - d) if i >= d else 0)
            fill = signed_mode * at(W - 1)
            right = collect(W, lambda i: at(i + d) if i + d < W else fill)
            return left, right

        a, b = shifted(distance % 2**W.bit_length())
        c, d = shifted(distance)
        rotate = distance if distance < W else 0
        ok = distance + N <= W
        start = distance if ok else W
        updated = collect(W, lambda i: (patch >> (i - start)) & 1
                          if start <= i < start + N else at(i))
        return dict(short_l=a, short_r=b, full_l=c, full_r=d, aligned=int(distance < W),
                    to_left=collect(W, lambda i: at((i - rotate) % W)),
                    to_right=collect(W, lambda i: at((i + rotate) % W)),
                    valid=int(ok), old=collect(N, lambda i: at(start + i)),
                    updated=updated)

    return dict(value=W, distance=K, signed_mode=1, patch=N), expected


def samples(shape, exhaustive):
    ports, expected = shape
    if exhaustive:
        values = product(*(range(1 << w) for w in ports.values()))
    else:
        rng = Random(repr(tuple(ports.values())))
        bounds = [sorted({0, 1, (1 << (w-1)) - 1, 1 << (w-1), (1 << w)-1})
                  for w in ports.values()]
        if "distance" in ports:
            w, n = ports["value"], ports["patch"]
            bounds[1] = sorted({*bounds[1], w - n, w - n + 1, w - 1, w})
        values = [*product(*bounds), *(tuple(rng.getrandbits(w) for w in ports.values())
                                       for _ in range(48))]
    rows = []
    for pair in values:
        pins = dict(zip(ports, pair, strict=True))
        rows.append(dict(inputs=pins, expect=expected(**pins)))
    return rows
