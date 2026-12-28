"""Registered full products. The result follows the accepted pair by one rising edge."""
from pathlib import Path
from itertools import chain

HERE = Path(__file__).resolve().parent
BASE = HERE.parent/"stage51timing/results.json"
PREFIX = (None, None, 0x0307, 0xffff, 0x8080, None, 0xff81, 0x807f, None)
COUNT = len(PREFIX)+65536+1


def trace(mode):
    previous = 0
    for sample in chain(PREFIX, (i ^ 0x807f for i in range(65536)), [0]):
        if sample is None:
            previous = 0
            yield 1, 0xff, 0x81, 0
            continue
        a, b = divmod(sample, 256)
        yield 0, a, b, previous
        x = a-256 if mode == 2 and a >= 128 else a
        y = b-256 if mode == 2 and b >= 128 else b
        previous = (x*y) % 65536


def stimulus(mode):
    return "".join(f"{rst}{a:02x}{b:02x}{result:04x}\n" for rst, a, b, result in trace(mode))
