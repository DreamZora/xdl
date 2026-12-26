"""Frozen source bindings and assumptions for the public experiment."""
from .analyze import Cone, check
from .cases import EXPECTED

PROJECTS = {
    "Quant": ["examples/conv/Quant.xdl"],
    "FixedPipe": ["examples/dsp/FixedPipe.xdl", "examples/mac/Mul8.xdl"],
    "Counter": ["examples/counter/next.xdl"],
    "Writeback": ["examples/conv/Writeback.xdl", "examples/conv/Quant.xdl"],
}


def point(**pins):
    return {key: (val, val) for key, val in pins.items()}


def addresses():
    """All valid output coordinates. No assumption on register values off-strobe."""
    for m in range(35):
        for n in range(5):
            yield point(base=(m // 4)*20, index=(m % 4)*4+n % 4, right=n // 4)


def cones(graphs):
    return (Cone(graphs["Quant"], "scaled", True, unsigned=("lane",)),
            Cone(graphs["Quant"], "rounded", True, unsigned=("lane",)),
            Cone(graphs["FixedPipe"], "nearest", True),
            Cone(graphs["Counter"], "count", False),
            Cone(graphs["Writeback"], "addr", False))


def analyze(graphs):
    scale, rounded, nearest, count, addr = cones(graphs)
    layer = [dict(value=(-438912, 442368), lane=(0, 4))]
    mac = [dict(wide=(-128 * 127 - 32768, 128 * 128 + 32767))]
    result = {
        "interface_34": check(scale, 34, [{}]),
        "interface_33": check(scale, 33, [{}], [dict(value=1431655766, lane=4)]),
        "layer_22": check(scale, 22, layer),
        "layer_21": check(scale, 21, layer, [dict(value=349526, lane=4)]),
        "layer_rounded": check(rounded, 14, layer),
        "direct_byte": check(rounded, 8, layer, [dict(value=10880, lane=4)]),
        "register_17": check(nearest, 10, [{}], [dict(wide=65472)]),
        "reachable_17": check(nearest, 10, mac),
        "counter": check(count, 4, [{}], [dict(count=15, clear=0, enable=1)], wrap=True),
        "address_local": check(addr, 8, [{}], allowed=(0, 174)),
        "address_job": check(addr, 8, list(addresses()), allowed=(0, 174)),
    }
    for name, (expected, line) in EXPECTED.items():
        row = result[name]
        if (row["status"], row["site"]["line"]) != (expected, line):
            raise ValueError(f"unexpected result for {name}: {row}")
    return result
