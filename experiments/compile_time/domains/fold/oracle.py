"""Predict the reduction and faults from the logical samples before packing."""

from functools import reduce
from itertools import product
import json
from operator import xor
from pathlib import Path
from random import Random

from experiments.legacy_release import ROOT as V1

HERE = Path(__file__).resolve().parent
ORIGINAL = V1 / "examples/native"
SHAPES = [(1, 1), (3, 2), (3, 4), (5, 13), (16, 8)]


def stride(n, w, tagged):
    if not tagged:
        return w
    # Smallest whole-byte packet able to carry any payload and channel.
    size = 8
    while size < w + 1 or 2 ** (size - w) < n:
        size += 8
    return size


def pins(n, w, tagged):
    return (dict(src_valid=1, src_data=n * stride(n, w, tagged), mode=2, dst_ready=1),
            dict(src_ready=1, dst_valid=1, dst_data=w+1))


def encode(items, w, mode, valid, ready, tagged, broken=-1, padding=0):
    fault = mode == 3 or broken != -1
    result = 1 << w if fault else (min(items), max(items), reduce(xor, items))[mode]
    expect = dict(src_ready=ready, dst_valid=valid, dst_data=result if valid else 0)
    step = stride(len(items), w, tagged)
    word = 0
    for i in reversed(range(len(items))):
        lane = items[i]
        if tagged:
            tag = i ^ int(i == broken)
            lane |= tag << w
            if padding:
                lane |= (1 << step) - (1 << (w + max(1, (len(items)-1).bit_length())))
        word = (word << step) | lane
    inputs = dict(src_valid=valid, src_data=word, mode=mode, dst_ready=ready)
    return dict(inputs=inputs, expect=expect)


def vectors(n, w, tagged):
    if (n, w) == (3, 4) and not tagged:
        for line in (ORIGINAL / "short.jsonl").read_text().splitlines():
            yield json.loads(line)
    limit = 1 << w
    rng = Random(66 + w + n)
    if n*w <= 6:
        samples = product(range(limit), repeat=n)
    else:
        samples = [[limit-1 if i == j else 0 for i in range(n)] for j in range(n)]
        samples.extend([[rng.randrange(limit) for _ in range(n)] for _ in range(32)])
    for items in samples:
        for mode, valid, ready in product(range(4), range(2), range(2)):
            yield encode(items, w, mode, valid, ready, tagged, padding=ready ^ (mode & 1))
    if tagged:
        for bad, mode, valid, ready in product(range(n), range(4), range(2), range(2)):
            yield encode(list(range(n)), w, mode, valid, ready, True, bad, 1)
