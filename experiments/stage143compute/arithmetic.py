"""Reference calculations over ordinary integers and MSB-first strings."""

from random import Random

from experiments.stage78lang import word

WIDTHS = (129, 255, 256, 257, 511, 512, 513, 1024, 2048, 4096)


def carry():
    top = 1 << 127
    rows = []
    for a, b, cin in ((0, 0, 0), (top, top, 0), (2 * top - 1, 0, 1),
                      (top, top - 2, 1), (2 * top - 1, 2 * top - 1, 1)):
        high, low = divmod(a + b + cin, 2 * top)
        rows.append(dict(inputs=dict(a=a, b=b, cin=cin), expect=dict(sum_out=low, carry=high)))
    return dict(a=128, b=128, cin=1), dict(sum_out=128, carry=1), rows


def lane(w):
    high = 1 << (w - 1)
    mask = 2 * high - 1
    rng = Random(143 + w)
    cases = [(0, 0, 0), (0, 1, 1), (high, high, w - 1), (mask, 1, 64),
             (high - 1, 1, 65), (high, high - 1, 127), (mask, mask, 128)]
    for k in (0, 1, 63, 64, 65, 127, 128, 129, w - 1, w, w + 1, 8191):
        for sign in (0, high):
            cases.append((sign | rng.getrandbits(w - 1), rng.getrandbits(w), k))
    for _ in range(16):
        cases.append((rng.getrandbits(w), rng.getrandbits(w), rng.randrange(w)))

    def signed(n):
        return n - (mask + 1) if n >= high else n

    rows = []
    for a, b, k in cases:
        a_bits, b_bits = word(a, w), word(b, w)
        # Concatenate then drop the low 65 bits and keep the next W.
        middle = int(a_bits[-65:] + b_bits[:-65], 2)
        # Majority at each position: agree on equal bits, else select the window.
        selected = (a & b) | (a & middle) | (b & middle)
        expected = dict(total=a + b, delta=(a - b) & mask,
                        signed_total=(signed(a) + signed(b)) % (2 << w),
                        eq=int(a == b), lower=int(a < b), signed_lower=int(signed(a) < signed(b)),
                        left=(a << k) & mask, right=a >> k, sign_fill=(signed(a) >> k) & mask,
                        middle=middle, selected=selected)
        rows.append(dict(inputs=dict(a=a, b=b, distance=k), expect=expected))
    outputs = dict(total=w + 1, delta=w, signed_total=w + 1, eq=1, lower=1, signed_lower=1,
                   left=w, right=w, sign_fill=w, middle=w, selected=w)
    return dict(a=w, b=w, distance=13), outputs, rows
