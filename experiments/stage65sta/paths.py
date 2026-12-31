"""Derive the complete one-step support independently of Xumi or the STA adapter."""

from collections import Counter
from functools import cache

from ..stage57sta.reference import require
from ..stage64map import DFF
from ..stage64sta import endpoints as old

TOP = "RestartMeter"
SIDES = ("tx", "rx")


def fence(side):
    return tuple(f"fence.{signal}[0]" for signal in (
        side+"_request", side+"_retry", side+"_response",
        f"xumi${side}_peer$meta", side+"_peer", f"xumi${side}_confirmed$meta", side+"_confirmed"))


STATE = {"tx": old.TX + fence("tx"), "rx": old.RX + fence("rx")}
PORTS = {s: (*old.PORTS[s+"_clk"], s+"_restart", s+"_busy") for s in SIDES}
REMOTE = {"tx": (old.ACK, fence("rx")[0], fence("rx")[2]),
          "rx": (old.REQ, fence("tx")[0], fence("tx")[2])}
CLOCK = {name: s+"_clk" for s in SIDES for name in STATE[s]+PORTS[s]}
EXPOSED = dict(zip((*old.QUEUE, *old.bus("accepted", 3), *old.bus("delivered", 3)),
                   (*old.bus("queued", 2), *old.bus("sent", 3), *old.bus("received", 3)), strict=True))
CHAINS = {(old.REQ, old.AM, "link.arrived[0]"), (old.ACK, old.CM, "link.confirmed[0]")}
for side in SIDES:
    _, request, response = REMOTE[side]
    CHAINS.update(((request, *fence(side)[3:5]), (response, *fence(side)[5:7])))
CROSSINGS = {(a, b) for a, b, _ in CHAINS}


def columns(width):
    # Row k is bit k of every packed column. Column i alternates 0/1 every 2**i rows.
    for i in range(width):
        block = 1 << i
        value = ((1 << block)-1) << block
        for j in range(i+1, width):
            value |= value << (1 << j)
        yield value


def local(side, inputs):
    # Work on every truth-table row simultaneously, including unreachable states.
    *link, req, retry, response, m0, peer, m1, confirmed, reset, data, restart, phase, ask, answer = inputs
    busy = req | retry | response | peer | confirmed | restart
    needed = req | retry | restart
    new_request = (needed & ~confirmed) | (req & restart)
    deferred = needed & confirmed & ~req
    if side == "tx":
        low, high, sent, first, seen, *count = link
        valid = ~(low & high) & ~busy
        update = valid & data
        issue = (low | high) & ~(sent ^ seen) & ~busy
        change = update ^ issue
        carry = change & (low ^ issue)
        step = (low ^ change, high ^ carry, sent ^ issue, phase, first)
        outputs = (valid, low, high, *count, busy)
    else:
        ack, first, seen, *count = link
        valid = (seen ^ ack) & ~busy
        update = valid & data
        step = (ack ^ update, phase, first)
        outputs = (valid, *count, busy)
    # A local restart clears only the corresponding accounting counter.
    for bit in count:
        step += ((bit ^ update) & ~restart,)
        update &= bit
    step += (new_request, deferred, peer, ask, m0, answer, m1)
    return tuple(v & ~reset for v in step) + outputs


@cache
def expected():
    support = set()
    for side in SIDES:
        reset, data, *outputs, restart, busy = PORTS[side]
        starts = (*STATE[side], reset, data, restart, *REMOTE[side])
        ends = (*STATE[side], *outputs, busy)
        inputs = tuple(columns(len(starts)))
        table = local(side, inputs)
        mask = (1 << (1 << len(starts))) - 1
        for end, value in zip(ends, table, strict=True):
            value &= mask
            for i, (start, column) in enumerate(zip(starts, inputs, strict=True)):
                # Compare rows differing only in bit i, restricted to lower partners.
                if (value ^ (value >> (1 << i))) & ~column:
                    support.add((start, end))
    require(old.expected() <= support and len(support) == 201, "unexpected restart support")
    require({(a, b) for a, b in support if CLOCK[a] != CLOCK[b]} == CROSSINGS, "wrong crossings")
    return frozenset(support)


def verify(resources, module=None):
    labels = {}
    links = []
    require(resources["aliases"].keys() == resources["registers"].keys() == resources["sync_controls"].keys(),
            "incomplete register records")
    if module is not None:
        counts = Counter(c["type"] for c in module["cells"].values())
        scopes = {k: c["connections"] for k, c in module["cells"].items() if c["type"] == "$scopeinfo"}
        require(counts == {**resources["cells"], "$scopeinfo": 3} and not module.get("memories")
                and scopes == {"fence": {}, "queue": {}, "link": {}}, "wrong hierarchy or cell inventory")
    for cell, (row,) in resources["aliases"].items():
        signal = row["signal"]
        label = signal.removeprefix(TOP+".")
        labels[cell] = label
        require(signal == TOP+"."+label and label in STATE["tx"]+STATE["rx"], signal)
        clk = CLOCK[label]
        require(resources["registers"][cell] == clk and resources["sync_controls"][cell] == clk[:2]+"_rst",
                f"wrong controls for {label}")
        links.append([clk, cell+".CLK"])
        if label in EXPOSED:
            links.append([cell+".Q", EXPOSED[label]])
        if module is not None:
            data = module["cells"][cell]
            pins = data["connections"]
            net, _, pos = label[:-1].partition("[")
            bit = module["netnames"][net]["bits"][int(pos)]
            require(data["type"] == DFF and pins["Q"] == [bit] and pins["RESET_B"] == ["1"]
                    and pins["CLK"] == module["ports"][clk]["bits"], f"wrong physical pin for {label}")
    require(len(labels) == resources["cells"][DFF] == 28 and len(set(labels.values())) == 28,
            "repeated state or wrong size")

    def endpoint(pin, role):
        if "/" not in pin:
            return pin
        cell, _, port = pin.partition("/")
        require(port == role, f"wrong pin {pin}")
        return labels[cell]

    pairs = [(endpoint(a, "Q"), endpoint(b, "D")) for a, b in resources["pairs"]]
    require(len(pairs) == len(set(pairs)) and set(pairs) == expected(),
            f"repeated or unexpected mapped dependency: {expected() ^ set(pairs)}")
    return pairs, {label: cell for cell, label in labels.items()}, links
