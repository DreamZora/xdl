"""Pin-level oracle for a processing element and its right or lower neighbour."""
from random import Random

SEED = 20261226
CONTROL = dict(clk=1, rst_n=1)
INPUTS = {
    "Pe": dict(**CONTROL, load_weight=1, weight_in=8, act_in=8, psum_in=32),
    "PeRow": dict(**CONTROL, load0=1, load1=1, weight_in=8, act_in=8, psum0=32, psum1=32),
    "PeColumn": dict(**CONTROL, load_weight=1, weight0=8, weight1=8, act0=8, act1=8, psum_in=32),
}
PAIR_OUTPUTS = dict(act_out0=8, psum_out0=32, dbg_weight0=8,
                    act_out1=8, psum_out1=32, dbg_weight1=8)
OUTPUTS = {
    "Pe": dict(act_out=8, psum_out=32, dbg_weight=8),
    "PeRow": PAIR_OUTPUTS,
    "PeColumn": PAIR_OUTPUTS,
}


def pins(top, load0, load1, w0, w1, x0, x1, p0, p1):
    """Select the ports at an internal cut. The load selector is outside it."""
    if top == "Pe":
        return dict(load_weight=load0, weight_in=w0 % 256, act_in=x0 % 256, psum_in=p0 % 2**32)
    if top == "PeRow":
        return dict(load0=load0, load1=load1, weight_in=w0 % 256, act_in=x0 % 256,
                    psum0=p0 % 2**32, psum1=p1 % 2**32)
    if top == "PeColumn":
        return dict(load_weight=load0, weight0=w0 % 256, weight1=w1 % 256,
                    act0=x0 % 256, act1=x1 % 256, psum_in=p0 % 2**32)
    raise ValueError(top)


def stimulus(top, quick):
    # Load, reload, hold, negative product, positive and negative overflow.
    # Positions are load0, load1, weights, activations, partial sums.
    directed = [
        (1, 0, -2, 7, 3, 2, 11, 33),
        (0, 1, 5, 0, 4, -5, 7, -37),
        (1, 0, -128, 127, -128, 4, -7, 5),
        (0, 0, 27, -31, -128, -128, 2**31 - 1, 2**31 - 1),
        (1, 0, 127, -128, 127, 127, -(2**31), -(2**31)),
        (1, 0, -1, 1, 127, -128, -1, 0),
        (0, 1, -128, -1, -1, 3, -1, -9),
    ]
    first = pins(top, *directed[0])
    yield dict(clk=0, rst_n=0, **first)
    yield dict(clk=1, rst_n=0, **first)
    for i, values in enumerate(directed):
        data = pins(top, *values)
        yield dict(clk=0, rst_n=1, **data)
        yield dict(clk=1, rst_n=1, **data)
        if i == 5:  # no edge anywhere in the pulse
            yield dict(clk=1, rst_n=0, **data)
            yield dict(clk=1, rst_n=1, **data)

    # Load again before resetting mid-stream at an active edge.
    yield dict(clk=0, rst_n=1, **first)
    yield dict(clk=1, rst_n=1, **first)
    yield dict(clk=0, rst_n=1, **first)
    yield dict(clk=1, rst_n=0, **first)
    yield dict(clk=0, rst_n=1, **first)
    yield dict(clk=1, rst_n=1, **first)
    if quick:
        return
    rng = Random(SEED)
    for i in range(512):
        column = rng.randrange(3)  # never assert both per-column selects
        data = pins(top, int(column == 0), int(column == 1),
                    *(rng.getrandbits(w) for w in (8, 8, 8, 8, 32, 32)))
        yield dict(clk=0, rst_n=1, **data)
        if i in (128, 384):  # also interrupt in the low phase
            yield dict(clk=0, rst_n=0, **data)
            yield dict(clk=0, rst_n=1, **data)
        yield dict(clk=1, rst_n=1, **data)


def mac(old, load, weight, activation, partial):
    """The resident weight, never the new input, contributes to this edge."""
    def signed(x):
        return x if x < 128 else x - 256

    result = partial + signed(old[2]) * signed(activation)
    return activation, result % 2**32, weight if load else old[2]


def vectors(top, quick=False):
    # Independent of Xumi expansion. A horizontal and a vertical cut use
    # different prior outputs of cell 0, never both on the same link.
    a = b = (0, 0, 0)
    previous = 0
    for p in stimulus(top, quick):
        if not p["rst_n"]:
            a = b = (0, 0, 0)
        elif p["clk"] and not previous:
            if top == "Pe":
                a = mac(a, p["load_weight"], p["weight_in"], p["act_in"], p["psum_in"])
            elif top == "PeRow":
                a, b = (mac(a, p["load0"], p["weight_in"], p["act_in"], p["psum0"]),
                        mac(b, p["load1"], p["weight_in"], a[0], p["psum1"]))
            else:
                a, b = (mac(a, p["load_weight"], p["weight0"], p["act0"], p["psum_in"]),
                        mac(b, p["load_weight"], p["weight1"], p["act1"], a[1]))
        previous = p["clk"]
        values = a if top == "Pe" else a + b
        yield dict(inputs=p, expect=dict(zip(OUTPUTS[top], values, strict=True)))
