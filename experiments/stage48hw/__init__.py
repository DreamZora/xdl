"""Independent fixed-width arithmetic. No call depends on an Xumi expression or IR."""
from itertools import product
from random import Random

from ..stage13.cases import Case

WIDTHS = (1, 2, 3, 4, 5, 17, 32, 64, 65, 129)


def shifts(x, w, distance):
    """Use floor division on a signed integer, including negative odd words."""
    base = 2 ** w
    power = 2 ** min(w, distance)
    signed = x if x < base // 2 else x - base
    return x * power % base, x // power, (signed // power) % base


def words(w):
    if w <= 5:
        return range(2 ** w)
    mid = 2 ** (w - 1)
    random = Random(48 + w)
    return [0, 1, mid - 1, mid, mid + 1, 2 * mid - 1, *(random.getrandbits(w) for _ in range(6))]


def distance(w, k):
    if w <= 5:
        amounts = range(2 ** k)
    else:
        hi = 2 ** (k - 1)
        amounts = sorted(n for n in {0, 1, w - 1, w, w + 1, hi, hi + 1, 2 * hi - 1} if n < 2 * hi)
    outputs = dict(left=w, logical_right=w, signed_right=w)
    vectors = [(dict(data_in=x, amount=n), dict(zip(outputs, shifts(x, w, n), strict=True)))
               for x, n in product(words(w), amounts)]
    return Case("Distance", dict(W=w, K=k), dict(data_in=w, amount=k), outputs, vectors)


def fixed(w):
    amounts = {"0": 0, "1": 1, "last": w - 1, "full": w, "past": w + 1, "huge": 2 ** 128 + 1}
    outputs = {op + label: w for label in amounts for op in "lrs"}
    outputs.update(sign_word=w, doubled=2 * w, one=1)
    vectors = []
    for x in words(w):
        binary = f"{x:0{w}b}"
        row = {op + label: y for label, n in amounts.items()
               for op, y in zip("lrs", shifts(x, w, n), strict=True)}
        row.update(sign_word=int(binary[0] * w, 2), doubled=int(binary * 2, 2), one=x % 2)
        vectors.append((dict(data_in=x), row))
    return Case("Fixed", dict(W=w), dict(data_in=w), outputs, vectors)


def cases():
    for w in WIDTHS:
        yield fixed(w)
        for k in sorted({w.bit_length(), (w + 1).bit_length()}):
            yield distance(w, k)
    for k in (1, 65, 129, 257):
        yield distance(17, k)
    # Nonuniform words expose incorrect block sizing even when all sign tests pass.
    for w, n in ((3, 5), (17, 7), (17, 8), (65, 1)):
        vectors = [(dict(data_in=x), dict(repeated=int(f"{x:0{w}b}" * n, 2))) for x in words(w)]
        yield Case("Copies", dict(W=w, N=n), dict(data_in=w), dict(repeated=w * n), vectors)


def paired(case):
    w = case.params["W"]
    return case.name == "Distance" and w <= 64 and w.bit_length() == case.params["K"]
