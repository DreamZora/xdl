"""Check exact byte offsets and signed samples with unbounded Python integers."""
from collections import Counter
from itertools import product
from random import Random

from ..stage39c import Design, require


def design(kind, width):
    w, s = width
    if kind == "a":
        return Design("Address", "", dict(rst=1, take=1, swap=1, row=w, col=w,
                                          row_step=s, col_step=s),
                      dict(offset=w+s+1), "row", "offset")
    return Design("Difference", "", dict(rst=1, valid=1, reverse=1, reading=w,
                                         baseline=w, gain=s, tag=2),
                  dict(done=1, data_out=w+s+1, tag_out=2), "reading", "data_out")


def edge(width):
    sign = 1 << (width-1)
    return sorted({0, sign-1, sign, 2*sign-1})


def inputs(kind, width):
    w, s = width
    pins = design(kind, width).inputs
    idle = dict.fromkeys(pins, 0)
    rng = Random(50000+100*w+s)
    yield idle | dict(rst=1)
    if kind == "a":
        for x, y, r, c, swap in product(edge(w), edge(w), edge(s), edge(s), (0, 1)):
            yield dict(rst=0, take=1, swap=swap, row=x, col=y, row_step=r, col_step=c)
    else:
        samples = product(edge(w), edge(w), edge(s), (0, 1))
        for t, (x, y, gain, reverse) in enumerate(samples):
            yield dict(rst=0, valid=1, reverse=reverse, reading=x, baseline=y, gain=gain, tag=t%4)
    # Drain the directed stream. Force a reset with a nonzero item in flight.
    yield idle
    yield {key: int(key != "rst") for key in pins}
    for i in range(256):
        yield {k: rng.getrandbits(n) for k, n in pins.items()} | dict(rst=int(i in (0, 53, 98, 99)))
    yield idle
    yield idle


def signed(x, width):
    return x if x < 2**(width-1) else x-2**width


def expected(kind, width, sequence, original=False):
    w, s = width
    held, prev = 0, None
    for p in sequence:
        if kind == "a":
            if p["rst"]:
                held = 0
            elif p["take"]:
                row, col = p["row"], p["col"]
                if original:
                    col = 0
                elif p["swap"]:
                    row, col = col, row
                held = row*p["row_step"] + col*p["col_step"]
            yield dict(offset=held)
        else:
            if p["rst"] or prev is None:
                yield dict(done=0, data_out=0, tag_out=0)
            else:
                delta = signed(prev["reading"], w)
                if not original:
                    delta -= signed(prev["baseline"], w)
                    if prev["reverse"]:
                        delta = -delta
                value = delta*signed(prev["gain"], s)
                yield dict(done=1, data_out=value % 2**(w+s+1), tag_out=prev["tag"])
            prev = p if p["valid"] and not p["rst"] else None


def rows_for(kind, width, sequence, original=False):
    before = None
    rows = []
    for inputs, after in zip(sequence, expected(kind, width, sequence, original), strict=True):
        r = dict(inputs=inputs, expect=after)
        if before is not None:
            r["before"] = before
        rows.append(r)
        before = after
    return rows


def vectors(kind, width):
    w, s = width
    rows = rows_for(kind, width, list(inputs(kind, width)))
    coverage = Counter()
    seen = set()
    for prev, row in zip(rows, rows[1:]):
        p, out = row["inputs"], row["expect"]
        old = prev["inputs"]
        if kind == "a":
            if p["rst"]:
                coverage["clear"] += int(prev["expect"]["offset"] > 0)
            elif p["take"]:
                seen.add(tuple(p[k] for k in ("row", "col", "row_step", "col_step", "swap")))
                coverage["carry"] += out["offset"] >> (w+s)
            else:
                coverage["hold"] += int(out["offset"] > 0)
        elif p["rst"]:
            coverage["clear"] += old["valid"]
        elif out["done"]:
            seen.add(tuple(old[k] for k in ("reading", "baseline", "gain", "reverse")))
            coverage["gap"] += 1-p["valid"]
            coverage["different_gain"] += old["gain"] != p["gain"]
            coverage["negative"] += out["data_out"] >> (w+s)
            coverage["extreme"] += (old["reading"] == 2**(w-1)
                                    and old["baseline"] == 2**(w-1)-1 and old["gain"] == 2**(s-1))
    bins = [edge(w), edge(w), edge(s)] + ([edge(s)] if kind == "a" else [])
    needed = set(product(*bins, (0, 1)))
    require(needed <= seen, "missing directed combination")
    coverage["directed"] = len(needed)
    if kind == "a":
        possible = 2*(2**w-1)*(2**s-1) >= 2**(w+s)
        require(bool(coverage["carry"]) == possible, coverage)
        require(coverage["hold"] > 0, coverage)
    else:
        require(all(coverage[k] > 0 for k in ("gap", "different_gain", "negative", "extreme")), coverage)
    require(coverage["clear"] > 0, coverage)
    return rows, dict(coverage)


def corrupt(kind, width, rows):
    """Simulate independent input wiring errors and predict their first failing samples."""
    w, s = width
    if kind == "a":
        mistakes = dict(step=lambda p, _: dict(col_step=p["col_step"] % 2**(s-1)),
                        swap=lambda p, _: dict(swap=0),
                        take=lambda p, _: dict(take=1))
    else:
        mistakes = dict(sign=lambda p, _: dict(reading=p["reading"] % 2**(w-1)),
                        reverse=lambda p, _: dict(reverse=0),
                        late=lambda p, nxt: dict(gain=nxt["gain"]),
                        tag=lambda p, _: dict(tag=p["tag"] & 1))
    for name, mutate in mistakes.items():
        bad = [r | dict(inputs=r["inputs"] | mutate(r["inputs"], nxt["inputs"]))
               for r, nxt in zip(rows, rows[1:]+[rows[-1]], strict=True)]
        faulty = expected(kind, width, [r["inputs"] for r in bad])
        first = next(i for i, out in enumerate(faulty, 1) if out != rows[i-1]["expect"])
        yield name, bad, first
