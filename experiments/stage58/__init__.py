"""Probe simultaneous captures, stalls, reset priority and opposite clock polarities."""
from collections import deque
from itertools import product
from pathlib import Path

from ..stage54bind import ROOT, require

HERE = Path(__file__).resolve().parent
EXAMPLE = ROOT / "examples/stage58"
DEPTH = {"Tagged": 2, "Falling": 3}
# Keep the output packing independent of both the package wiring and Xumi declarations.
# Bit 0 is data and bit 1 is its tag for Tagged. Both resets set the observed bus to 2.
CASES = {"Tagged": 256, "Falling": 512}
FAULTS = {
    "Tagged": ("early", "swap", "blocked_reset", "free_run", "rerouted"),
    "Falling": ("early", "wrong_edge"),
}


def stimulus(top):
    """Inject each old history, try one update, then shift the entire result out."""
    rising = top == "Tagged"
    depth = DEPTH[top]

    def steps():
        yield True, True, 0
        for old in product(range(4), repeat=depth):
            for reset, ce, data in product((False, True), (False, True) if rising else (True,), range(4)):
                for item in old:
                    yield False, True, item
                yield reset, ce, data
                for i in range(depth - 1):
                    yield False, True, i

    def inputs(active, reset, ce, data):
        row = dict(clk=int(active == rising), rst=int(reset == rising))
        if rising:
            return dict(row, ce=int(ce), d=data & 1, tag=data >> 1)
        return dict(row, d=data)

    for reset, ce, data in steps():
        # Stop at both levels. Change everything except the clock after sampling.
        yield inputs(False, reset, ce, data)
        yield inputs(True, reset, ce, data)
        yield inputs(True, not reset, not ce, data ^ 3)
        yield inputs(False, not reset, not ce, data ^ 3)


def predict(top, vectors, fault=""):
    require(not fault or fault in FAULTS[top], fault)
    rising = top == "Tagged"
    edge = int(rising or fault == "wrong_edge")
    depth = DEPTH[top] - int(fault == "early")
    queue = deque([None] * depth, maxlen=depth)
    prev = None
    for row in vectors:
        if row["clk"] == edge and prev == 1 - edge:
            reset = row["rst"] == int(rising)
            advance = row.get("ce", 1) or fault == "free_run"
            if reset and (fault != "blocked_reset" or advance):
                queue.extend([2] * depth)
            elif advance:
                word = row["d"] | (row.get("tag", 0) << 1)
                if fault == "swap":
                    word = (word >> 1) | ((word & 1) << 1)
                queue.append(word)
        prev = row["clk"]
        yield queue[0]


def logical(top, word):
    if top == "Tagged":
        return dict(q=None if word is None else word & 1, tag_q=None if word is None else word >> 1)
    return dict(q=word)
