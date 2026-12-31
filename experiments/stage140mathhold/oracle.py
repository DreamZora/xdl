"""Integer reference, independent of tree topology and Xumi width functions."""
from itertools import product
from random import Random

CONFIGS = ((1, 1), (3, 2), (5, 4), (7, 65))


def widths(n, w):
    size = w + (n - 1).bit_length()
    return (dict(weights=n*w, occupied=n, base=size),
            dict(increment=size, meter=size, clipped=1))


def weigh(items, occupied, base, limit):
    inc = sum(v for i, v in enumerate(items) if (occupied >> i) & 1)
    actual = base + inc
    return dict(increment=inc, meter=min(limit, actual), clipped=int(actual > limit))


def shelves(n, w):
    limit = (1 << widths(n, w)[1]['meter']) - 1
    mask = (1 << n) - 1
    high = (1 << w) - 1
    rng = Random(140000 + n + 100*w)
    if n <= 3:
        trials = product(product(range(high + 1), repeat=n), range(mask+1), range(limit+1))
    else:
        trials = [([high]*n, bits, base)
                  for bits in [0, mask, *(1 << i for i in range(n))]
                  for base in (0, limit - bits.bit_count()*high,
                               min(limit, limit - bits.bit_count()*high + 1), limit)]
        for _ in range(256):
            items = [rng.getrandbits(w) for _ in range(n)]
            active = rng.getrandbits(n)
            total = weigh(items, active, 0, limit)['increment']
            for base in (limit-total, min(limit, limit-total+1), rng.randint(0, limit)):
                trials.append((items, active, base))
    for items, active, base in trials:
        weights = sum(v << (i*w) for i, v in enumerate(items))
        yield dict(weights=weights, occupied=active, base=base), weigh(items, active, base, limit)


def parcels():
    rng = Random(7140)
    for valid in range(32):
        for items in ([15]*5, [2, 7, 3, 1, 12], *(list(rng.randrange(16) for _ in range(5))
                                                 for _ in range(12))):
            n = sum(value for lane, value in enumerate(items) if valid & (1 << lane))
            for before in (0, 127 - n, min(127, 128 - n), 127, rng.randrange(128)):
                for discard in (0, 1):
                    data = dict(parcels=sum(v << (4*i) for i, v in enumerate(items)),
                                usable=valid, prior=before, discard=discard)
                    amount = before if discard else n + before
                    yield data, dict(amount=n, load=min(amount, 127), over=int(amount > 127))
