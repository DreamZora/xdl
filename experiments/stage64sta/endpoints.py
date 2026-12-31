"""Recover support by flipping one input bit across a domain's complete truth table."""

from itertools import product
from functools import cache

from experiments.stage57sta.reference import require


def bus(name, width):
    return tuple(f"{name}[{i}]" for i in range(width))


def bits(value, width):
    return tuple((value >> i) & 1 for i in range(width))


REQ, ACK = "link.req[0]", "link.ack[0]"
AM, CM = "link.xumi$arrived$meta[0]", "link.xumi$confirmed$meta[0]"
QUEUE = bus("queue.count", 2)
TX = (*QUEUE, REQ, CM, "link.confirmed[0]", *bus("accepted", 3))
RX = (ACK, AM, "link.arrived[0]", *bus("delivered", 3))
PORTS = {
    "tx_clk": ("tx_rst", "offer", "ready", *bus("queued", 2), *bus("sent", 3)),
    "rx_clk": ("rx_rst", "take", "pending", *bus("received", 3)),
}
CLOCK = {name: clock for clock, group in (("tx_clk", TX), ("rx_clk", RX))
         for name in (*group, *PORTS[clock])}
CROSSINGS = {(REQ, AM), (ACK, CM)}


def transmit(q0, q1, req, meta, confirmed, a, b, c, rst, offer, ack):
    occupancy = 2*q1 + q0
    space = occupancy < 3
    accept = space and offer
    issue = occupancy > 0 and req == confirmed
    count = a + 2*b + 4*c
    state = (*bits(occupancy + accept - issue, 2), req ^ issue, ack, meta, *bits(count + accept, 3))
    return (*((0,)*len(TX) if rst else state), space, q0, q1, a, b, c)


def receive(ack, meta, arrived, a, b, c, rst, take, req):
    pending = ack != arrived
    deliver = pending and take
    count = a + 2*b + 4*c
    state = (ack ^ deliver, req, meta, *bits(count + deliver, 3))
    return (*((0,)*len(RX) if rst else state), pending, a, b, c)


@cache
def expected():
    pairs = set()
    for domain, state, other, run in (("tx_clk", TX, ACK, transmit), ("rx_clk", RX, REQ, receive)):
        reset, data, *outputs = PORTS[domain]
        starts = (*state, reset, data, other)
        ends = (*state, *outputs)
        table = {x: run(*x) for x in product((0, 1), repeat=len(starts))}
        for x, row in table.items():
            for i, start in enumerate(starts):
                if x[i]:
                    continue
                flipped = table[x[:i]+(1,)+x[i+1:]]
                for end, a, b in zip(ends, row, flipped, strict=True):
                    if a != b:
                        pairs.add((start, end))
    return frozenset(pairs)


def verify(resources, module=None):
    """Reconcile logical bits with cell Q nets and the source aliases in the report."""
    aliases = resources["aliases"]
    require(aliases.keys() == resources["registers"].keys() == resources["sync_controls"].keys(),
            "missing register metadata")
    labels = {}
    for cell, (row,) in aliases.items():
        label = row["signal"].removeprefix("BufferedMeter.")
        labels[cell] = label
        require(label in TX + RX, label)
        require(resources["registers"][cell] == CLOCK[label] and
                resources["sync_controls"][cell] == CLOCK[label].replace("_clk", "_rst"),
                f"wrong controls for {label}")
        if module is not None:
            signal, _, index = label[:-1].partition("[")
            bit = module["netnames"][signal]["bits"][int(index)]
            pins = module["cells"][cell]["connections"]
            require(pins["Q"] == [bit] and pins["CLK"] == module["ports"][CLOCK[label]]["bits"],
                    f"wrong Q or clock pin for {label}")
    require(len(labels) == 14 and set(labels.values()) == set(TX + RX), "state count or alias mismatch")

    def logical(pin, side):
        if "/" not in pin:
            return pin
        cell, _, kind = pin.partition("/")
        require(kind == side, f"wrong endpoint role {pin}")
        return labels[cell]

    pairs = [(logical(a, "Q"), logical(b, "D")) for a, b in resources["pairs"]]
    require(len(pairs) == len(set(pairs)) and set(pairs) == expected(),
            f"unexpected, repeated or missing pairs: {expected() ^ set(pairs)}")
    return pairs
