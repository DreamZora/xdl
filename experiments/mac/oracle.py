"""Arithmetic and temporal contract for N1a, independent of the DUT implementation."""

from pathlib import Path
from random import Random

ROOT = Path(__file__).resolve().parents[2] / "examples" / "mac"
SOURCES = tuple(ROOT / f"{top}.xum" for top in ("Mac2", "Mac1", "Mul8"))
INPUTS = dict(rst=1, load0=1, load1=1, w0=8, w1=8, act=8, psum=32)
OUTPUTS = dict(weight0=8, weight1=8, act0=8, act1=8, sum0=32, sum1=32)
SEED = 192837
MASK = (1 << 32) - 1


def signed(byte):
    return int.from_bytes(bytes([byte]), "big", signed=True)


def products():
    for a in range(256):
        for b in range(256):
            yield dict(a=a, b=b), None, dict(product=(signed(a) * signed(b)) & 0xffff)


def stimuli():
    # Start with simultaneous reset and load. Different adjacent values disambiguate
    # old weight vs new weight, current vs previous activation and partial sum.
    yield dict(rst=1, load0=1, load1=1, w0=8, w1=9, act=10, psum=11)
    yield dict(rst=0, load0=1, load1=1, w0=255, w1=2, act=3, psum=7)
    yield dict(rst=0, load0=0, load1=0, w0=42, w1=43, act=4, psum=0)
    yield dict(rst=0, load0=1, load1=0, w0=128, w1=0, act=129, psum=0x7fffffff)
    yield dict(rst=0, load0=0, load1=1, w0=64, w1=128, act=128, psum=0xffffffff)
    yield dict(rst=0, load0=0, load1=0, w0=0, w1=0, act=1, psum=0x80000000)
    yield dict(rst=1, load0=1, load1=0, w0=42, w1=0, act=37, psum=1)
    rng = Random(SEED)
    for i in range(7, 4096):
        yield dict(rst=int(i % 257 == 0), load0=i & 1, load1=(i >> 1) & 1,
                   w0=rng.randrange(256), w1=rng.randrange(256), act=rng.randrange(256),
                   psum=rng.randrange(1 << 32))


def chain():
    """At an edge, first sample all old weights and stage 0 outputs."""
    old = None
    for p in stimuli():
        if p["rst"]:
            after = dict.fromkeys(OUTPUTS, 0)
        else:
            first = p["psum"] + signed(p["act"]) * signed(old["weight0"])
            last = old["sum0"] + signed(old["act0"]) * signed(old["weight1"])
            after = dict(weight0=p["w0"] if p["load0"] else old["weight0"],
                         weight1=p["w1"] if p["load1"] else old["weight1"],
                         act0=p["act"], act1=old["act0"], sum0=first & MASK, sum1=last & MASK)
        yield p, old, after
        old = after


# Each replacement is applied to an isolated source copy before recompiling.
# The final tuple gives the first incorrect observed sample, pin and actual value.
FAULTS = {
    "zero_extension": ("Mac1", "bit_at(mul.product, 15)", "bit_at(mul.product, 15) & 0",
                       (3, "sum0", 65532)),
    "swapped_neighbors": ("Mac2", "first.act_out\n        drive act1 = second.act_out",
                          "second.act_out\n        drive act1 = first.act_out", (2, "act0", 0)),
    "bypass_neighbor": ("Mac2", "act = first.act_out", "act = act", (2, "act1", 3)),
}
