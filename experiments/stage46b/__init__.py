"""Known-value pin models. Neither stimuli nor answers depend on the compiler."""

from itertools import product
from random import Random

from ..baselines import cordic
from ..rv32.parts.oracle import lane_vectors
from ..stage13.cases import Case


def width(value):
    return max(1, value.bit_length())


def encode(digits):
    # Binary reflected Gray code changes at transitions in the digit string.
    return int("".join(str(int(a != b)) for a, b in zip("0"+digits, digits)), 2)


def word_outputs(w, value, index):
    digits = f"{value:0{w}b}"
    n = digits.count("1")
    binary = "".join(str(digits[:i].count("1") % 2) for i in range(1, w+1))
    return dict(gray=encode(digits), binary=int(binary, 2), one_hot=(1 << index) if index < w else 0,
                in_range=int(index < w), position=digits[::-1].index("1") if n == 1 else 0,
                valid=int(n == 1), multiple=int(n > 1), count=n,
                leading=w-len(digits.lstrip("0")), trailing=w-len(digits.rstrip("0")),
                any_set=int(n != 0), all_set=int(n == w), parity=n % 2)


def patterns(w):
    rng = Random(46000+w)
    mask = (1 << w) - 1
    yield 0
    yield mask
    for i in range(w):
        yield 1 << i
        yield mask ^ (1 << i)
    yield from (rng.getrandbits(w) for _ in range(96))


def word(w):
    iw, cw = width(w-1), width(w)
    if w <= 8:
        pairs = product(range(1 << w), range(1 << iw))
    else:
        pairs = ((d, i % (1 << iw)) for i, d in enumerate(patterns(w)))
    rows = [(dict(data_in=d, index=i), word_outputs(w, d, i)) for d, i in pairs]
    return Case("Word", dict(W=w), dict(data_in=w, index=iw),
                dict(gray=w, binary=w, one_hot=w, in_range=1, position=iw, valid=1, multiple=1,
                     count=cw, leading=cw, trailing=cw, any_set=1, all_set=1, parity=1), rows)


def select(n, w, *, wide=False):
    iw = width(n-1)
    rng = Random(46200+n+w)
    words = range(1 << (n*w)) if n*w <= 6 else [
        0, (1 << (n*w))-1, *[rng.getrandbits(n*w) for _ in range(64)]]
    if n*w > 128 and not wide:
        # Keep a distinct tag and exercise bit 64 of every input word. The
        # full 66-payload run remains in the interpreter sweep.
        tags = sum(((1 << (w-1)) | i) << (w*i) for i in range(n))
        words = [words[0], words[1], tags, words[2]]
    rows = []
    for data, i in product(words, range(1 << iw)):
        fields = f"{data:0{w*n}b}"
        chunks = [int(fields[j:j+w], 2) for j in range(0, len(fields), w)]
        rows.append((dict(words=data, index=i), dict(data_out=chunks[-i-1] if i < n else 0,
                                                     valid=int(i < n))))
    return Case("Select", dict(N=n, W=w), dict(words=w*n, index=iw), dict(data_out=w, valid=1), rows)


def cases():
    for w in (1, 3, 5, 8, 17, 32, 63, 64):
        yield word(w)
    for n, w in ((1, 1), (2, 1), (3, 2), (4, 8), (5, 17), (15, 1), (16, 65)):
        yield select(n, w)
    yield Case("Encoder", dict(W=65), dict(binary=65), dict(gray=65),
               [(dict(binary=x), dict(gray=encode(f"{x:065b}"))) for x in patterns(65)])
    yield Case("Lane32", {}, dict(offset=2, size=2, unsigned_load=1, word=32, store_data=32),
               dict(aligned=1, load=32, byte_en=4, wdata=32), list(lane_vectors()))
    rows, _ = cordic.suite()
    yield Case("Cordic", {}, dict(clk=1, **cordic.INPUTS), cordic.OUTPUTS, rows, 74)
