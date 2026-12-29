"""Fourth-round blind edit. A set of possible outcomes per state bit."""
from functools import cache
from itertools import product
from pathlib import Path
from random import Random

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LIBRARY = HERE.parent / "mask" / "optimization"
WIDTHS = (8, 65)
FORMS = ("manual", "reuse")


@cache
def lane(q, d, m):
    # Include the hold choice as a single outcome with no change, even if q is X.
    choices = {"x": "01", "0": "0", "1": "1"}
    outcomes = set()
    for before, bit, write in product(*(choices[c] for c in (q, d, m))):
        after = bit if write == "1" else before
        outcomes.add((after, after != before))
    values = {v for v, _ in outcomes}
    return (values.pop() if len(values) == 1 else "x",
            all(change for _, change in outcomes), any(change for _, change in outcomes))


def sequence(w):
    zero, full, unknown = (s * w for s in "01x")
    pattern = ("10" * w)[:w]
    yield 1, 1, full, full
    yield 0, 1, pattern, full
    yield 0, 1, pattern, unknown
    yield 0, 1, full, unknown
    yield 0, 1, unknown, zero
    yield 0, 0, zero, full
    yield 0, 1, zero, full
    yield 0, 1, unknown, "1" + zero[1:]
    yield 0, 1, full, "0" + full[1:]
    yield 1, 0, unknown, unknown
    for q, d, m in product("01x", repeat=3):
        yield 0, 1, q * w, full
        yield 0, 1, d * w, m * w
    for k in range(w):
        one = zero[:k] + "1" + zero[k+1:]
        yield 0, 1, zero, full
        yield 0, 1, full, one
        yield 0, 1, one, unknown
        yield 0, 1, zero, unknown
        yield 0, 1, full, one.replace("0", "x")
    rng = Random(9207 + w)
    for alphabet in ("01", "01x"):
        for tick in range(128):
            yield (int(tick % 47 == 0), int(tick % 7 != 3),
                   "".join(rng.choices(alphabet, k=w)), "".join(rng.choices(alphabet, k=w)))
    yield 1, 1, unknown, unknown


def trace(w):
    state = dict(word="x" * w, changed="x")
    for rst, apply, data, mask in sequence(w):
        inputs = dict(rst=str(rst), apply=str(apply), data=data, mask=mask)
        yield dict(clk="0", **inputs), state
        if rst:
            state = dict(word="0" * w, changed="0")
        elif not apply:
            state = dict(word=state["word"], changed="0")
        else:
            bits = [lane(*t) for t in zip(state["word"], data, mask, strict=True)]
            definite, possible = any(b[1] for b in bits), any(b[2] for b in bits)
            state = dict(word="".join(b[0] for b in bits), changed="1" if definite else "x" if possible else "0")
        yield dict(clk="1", **inputs), state
