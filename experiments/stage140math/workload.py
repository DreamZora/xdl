"""Integer oracles. No reduction tree, finite-width adder or signal graph."""
from itertools import product
from random import Random


def reduction(n, w):
    inputs = dict(terms=n*w)
    outputs = dict(total=w+(n-1).bit_length())
    full = (1 << w) - 1
    rng = Random(140)
    if n*w <= 12:
        groups = product(range(1 << w), repeat=n)
    else:
        groups = [[0]*n, [full]*n]
        groups.extend([int(i == k)*full for i in range(n)] for k in range(n))
        groups.extend([rng.getrandbits(w) for _ in range(n)] for _ in range(64))
    rows = [dict(inputs=dict(terms=sum(v << (i*w) for i, v in enumerate(items))),
                 expect=dict(total=sum(items))) for items in groups]
    return inputs, outputs, rows


def addition(w):
    limit = (1 << w) - 1
    rng = Random(141)
    if w <= 5:
        pairs = product(range(1 << w), repeat=2)
    else:
        pairs = list(product((0, 1, limit//2, limit//2+1, limit-1, limit), repeat=2))
        pairs.extend((rng.getrandbits(w), rng.getrandbits(w)) for _ in range(64))
    rows = [dict(inputs=dict(a=a, b=b), expect=dict(sum=min(a+b, limit), clipped=int(a+b > limit)))
            for a, b in pairs]
    return dict(a=w, b=w), dict(sum=w, clipped=1), rows


def quota(n, w):
    width = w + (n-1).bit_length()
    limit = (1 << width) - 1
    mask, word = (1 << n)-1, (1 << w)-1
    all_max = (1 << (n*w))-1
    rng = Random(142)
    # Default 3x4: 45 + (15+3) = 63 exactly; the next word clips.
    prefix = [(1, 0, mask, all_max), (0, 0, mask, all_max),
              (0, 0, mask, ((3 << w) | word) & all_max), (0, 0, 1, 1),
              (0, 0, 0, all_max), (0, 1, mask, all_max),
              (0, 0, mask & 5, 0x438 & all_max), (1, 0, 1, all_max)]
    steps = prefix + [(int(i % 51 == 50), int(i % 13 == 11), rng.getrandbits(n),
                       rng.getrandbits(n*w)) for i in range(256)]
    rows = []
    count = 0
    for rst, clear, grants, requests in steps:
        offered = sum((requests >> (i*w)) & word for i in range(n) if grants & (1 << i))
        pins = dict(rst=rst, clear=clear, grants=grants, requests=requests)
        row = dict(inputs=pins)
        if rows:
            row["before"] = dict(offered=offered, used=min(limit, count), exceeded=int(count > limit))
        count = 0 if rst or clear else count + offered
        row["expect"] = dict(offered=offered, used=min(limit, count), exceeded=int(count > limit))
        rows.append(row)
    inputs = dict(clk=1, rst=1, clear=1, grants=n, requests=n*w)
    return inputs, dict(offered=width, used=width, exceeded=1), rows


def sensor(w):
    width = w + 2
    limit = (1 << width) - 1
    rng = Random(143)
    word = (1 << w) - 1
    hot = [word]*3
    steps = [(1, 0, hot, 0, 0), (0, 1, hot, limit-3*word, 0),
             (0, 1, hot, limit, 0), (0, 1, hot, limit, 1), (0, 0, hot, 0, 0),
             (0, 1, hot, 0, 1), (1, 1, hot, limit, 0)]
    steps.extend((int(i % 41 == 10), rng.getrandbits(1), [rng.getrandbits(w) for _ in range(3)],
                  rng.getrandbits(width), rng.getrandbits(1)) for i in range(256))
    rows, full, last = [], False, 0

    def pins(ready):
        return dict(ready_in=int(not full or ready), valid_out=int(full),
                    reading=min(limit, last), clipped=int(last > limit))

    for rst, valid, items, bias, ready in steps:
        row = dict(inputs=dict(rst=rst, valid_in=valid,
                               samples=sum(v << (i*w) for i, v in enumerate(items)),
                               bias=bias, ready_out=ready))
        if rows:
            row["before"] = pins(ready)
        if rst:
            full, last = False, 0
        elif ready or not full:
            full = bool(valid)
            if full:
                last = sum(items) + bias
        row["expect"] = pins(ready)
        rows.append(row)
    inputs = dict(clk=1, rst=1, valid_in=1, samples=3*w, bias=width, ready_out=1)
    return inputs, dict(ready_in=1, valid_out=1, reading=width, clipped=1), rows
