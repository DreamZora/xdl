"""Evaluate one bit by enumerating every binary completion, including the mask."""
from itertools import product
from pathlib import Path

from ..holdout import original
from ..legacy_release import ROOT as V1

HERE = Path(__file__).resolve().parent
CURRENT = V1 / "stdlib/trial/XMaskMerge.xdl"
BEFORE = original(HERE) / "before/XMaskMerge.xdl"
CASES = tuple("".join(t) for t in product("01x", repeat=3))


def expected(case):
    possible = [("01" if bit == "x" else bit) for bit in case]
    outcomes = set()
    for prior, new, mask in product(*possible):
        merged = new if mask == "1" else prior
        outcomes.add((merged, str(int(merged != prior))))
    return "".join(values[0] if len(set(values)) == 1 else "x"
                   for values in zip(*outcomes, strict=True))


def vectors():
    for case in CASES:
        pins = dict(clk=0, rst=0)
        for port, bit in zip("abm", case, strict=True):
            pins[port] = int(bit == "1")
            pins[port + "x"] = int(bit == "x")
        yield pins, dict(zip(("merged", "changed"), expected(case), strict=True))
