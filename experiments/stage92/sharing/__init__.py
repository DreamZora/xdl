"""Independent replay vectors for the two declaration-sharing comparisons."""
from itertools import product
from pathlib import Path

from experiments.stage91.composition import expected, vectors

HERE = Path(__file__).resolve().parent
POINTS = {"pipe": [dict(N=n, W=w) for n, w in ((1, 1), (3, 3), (4, 33))],
          "monitor": [dict(W=w) for w in (1, 3, 13)]}


def stimuli(suite, params, *, inclusive=False, missed=False):
    w = params["W"]
    if suite == "pipe":
        for row, result in zip(vectors(w), expected(params["N"], w)):
            item = dict(inputs=row, expect=result["after"])
            if result["before"] is not None:
                item["before"] = result["before"]
            yield item
        return
    # At small widths enumerate all pairs, including inverted and empty ranges.
    end = 2**w - 1
    values = range(end + 1) if w <= 3 else [0, 1, 2, end // 2, end - 1, end]
    for lo, hi, sample, addr in product(values, repeat=4):
        stop = hi + int(inclusive)
        band = range(lo, stop)
        window = range(lo, hi if missed else stop)
        hit = addr in window
        yield dict(inputs=dict(sample=sample, addr=addr, lo=lo, hi=hi),
                   expect=dict(alarm=int(sample not in band), hit=int(hit),
                               offset=addr - lo if hit else 0))
