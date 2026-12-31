"""Independent three-cycle product oracle and frozen UP5K trial matrix."""
from collections import deque
from itertools import chain
from pathlib import Path

from experiments.legacy_release import ROOT as V1

HERE = Path(__file__).resolve().parent
SOURCES = dict(nibbles=HERE/"three/Product.xum", rows=V1/"examples/stage52pipe/Product.xdl")
BASE = HERE.parent/"stage51timing/results.json"
PLANS = {f"{name}/{op}/{fmt}": (name, mode, fmt) for name in SOURCES
         for op, mode in (("unsigned", 1), ("signed", 2)) for fmt in ("rtlil", "gates")}
LATENCY = 3
PREFIX = (None, None, 0x0307, 0xffff, 0x8080, 0x807f, 0x7f80, None, None)
SAMPLES = len(PREFIX) + 65536 + LATENCY


def trace(mode):
    """None denotes reset. Each other edge accepts one input, including flush zeros."""
    q = deque()
    pairs = (i ^ 0x807f for i in range(65536))
    for pair in chain(PREFIX, pairs, [0]*LATENCY):
        if pair is None:
            q.clear()
            yield 1, 0xff, 0x81, 0
            continue
        a, b = divmod(pair, 256)
        x = a-256 if mode == 2 and a >= 128 else a
        y = b-256 if mode == 2 and b >= 128 else b
        q.append(x*y % 65536)
        yield 0, a, b, q.popleft() if len(q) > LATENCY else 0


def stimulus(mode):
    return "".join(f"{rst}{a:02x}{b:02x}{result:04x}\n" for rst, a, b, result in trace(mode))
