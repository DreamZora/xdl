"""Three-corner measurements of registered lowest-set-bit selectors."""
from itertools import combinations
from pathlib import Path
from random import Random

from experiments.legacy_release import ROOT as V1
from experiments.stage30b.tree import generate

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WIDTHS = (32, 65)
IMPLEMENTATIONS = ("original", "prefix", "tree")
FORMATS = ("rtlil", "gates")


def source(name, width):
    if name == "tree":
        return generate(width)
    directory = {"original": V1/"stdlib/std", "prefix": HERE.parent/"stage30b/prefix"}[name]
    return (directory/"XFirstOne.xum").read_text()


def pairs(width):
    """Boolean support from the specification, independent of synthesized topology."""
    for bit in range(width):
        entry = f"entry[{bit}]"
        yield f"req[{bit}]", entry
        yield f"picked[{bit}]", f"selected[{bit}]"
        for output in range(bit, width):
            yield entry, f"picked[{output}]"
        yield entry, "any_r[0]"
        yield entry, "many_r[0]"
    yield "any_r[0]", "valid"
    yield "many_r[0]", "multiple"


def vectors(width):
    rng = Random(30_003 + width)
    yield 0
    yield (1 << width)-1
    for bit in range(width):
        yield 1 << bit
    for i, j in combinations(range(width), 2):
        yield (1 << i) | (1 << j)
    for _ in range(64):
        yield rng.getrandbits(width)


def oracle(value, width):
    bits = [i for i in range(width) if value >> i & 1]
    return (1 << bits[0] if bits else 0), int(bool(bits)), int(len(bits) > 1)
