"""Independent queue model. It does not consult the compiled widths or layout."""
from random import Random

from experiments.constant_math.hold.fixtures import Case


def depot():
    rng = Random(25011)
    inputs = dict(rst=1, west_valid=1, west_item=18, east_valid=1, east_item=18,
                  w_ready=1, w_note=3, e_ready=1, e_note=3)
    outputs = dict(west_ready=1, west_note=3, east_ready=1, east_note=3,
                   w_valid=1, w_item=18, e_valid=1, e_item=18)
    lanes = (("west", "w"), ("east", "e"))
    offers = [None, None]
    queues = [[], []]
    stats = [dict(accepted=0, delivered=0, cancelled=0, blocked=0) for _ in lanes]
    rows = []
    for n in range(421):
        x = dict(rst=int(n in (0, 8, 37, 111, 279)))
        for i, (src, dst) in enumerate(lanes):
            if n < 417 and offers[i] is None and (n <= 9 or rng.randrange(6) > 0):
                tag = (n + i * 7) % 16
                route = (n - i) % 4
                cells = sum(rng.randrange(4) << (2*k) for k in range(6))
                offers[i] = (tag << 14) + (route << 12) + cells
            x[src+"_valid"] = int(offers[i] is not None)
            x[src+"_item"] = offers[i] or 0
            x[dst+"_ready"] = int(n >= 417 or (n < 9 and n % 3 == i) or (n > 9 and rng.randrange(2)))
            x[dst+"_note"] = (n * 3 + i + 1) % 8
        def sample():
            y = {}
            for i, (src, dst) in enumerate(lanes):
                q = queues[i]
                y[src+"_ready"] = int(not q or x[dst+"_ready"])
                y[src+"_note"] = x[dst+"_note"]
                y[dst+"_valid"] = int(bool(q))
                y[dst+"_item"] = q[0] if q else 0
            return y
        row = dict(inputs=x)
        if n:
            row["before"] = sample()
        for i, (src, dst) in enumerate(lanes):
            s = stats[i]
            q = queues[i]
            if x["rst"]:
                s["cancelled"] += len(q)
                q.clear()
                offers[i] = None
                continue
            if q and x[dst+"_ready"]:
                q.pop()
                s["delivered"] += 1
            if offers[i] is not None:
                if not q:
                    q.append(offers[i])
                    s["accepted"] += 1
                    offers[i] = None
                else:
                    s["blocked"] += 1
        row["expect"] = sample()
        rows.append(row)
    assert not any(queues) and not any(offers)
    assert all(s["cancelled"] and s["accepted"] == s["delivered"] + s["cancelled"] for s in stats)
    return Case("depot", {}, {}, inputs, outputs, {}, rows), stats


def report(original=False):
    width = 7 if original else 9
    inputs = dict(rst=1, src_valid=1, src_item=width, dst_ready=1)
    outputs = dict(src_ready=1, dst_valid=1, dst_item=width)
    if not original:
        outputs["alert"] = 1
    rows = []
    pending = []
    seen = set()

    def edge(rst, offer, raw, ready):
        def sample():
            word = pending[0] if pending else 0
            y = dict(src_ready=int(not pending or ready), dst_valid=int(bool(pending)), dst_item=word)
            if not original:
                tag, fault, value = word // 64, (word // 32) % 2, word % 32
                y["alert"] = int(fault and tag != 0 and bool(pending))
            return y
        row = dict(inputs=dict(rst=rst, src_valid=offer, src_item=raw, dst_ready=ready))
        if rows:
            row["before"] = sample()
        if rst:
            pending.clear()
        else:
            if pending and ready:
                seen.add(pending.pop())
            if offer and not pending:
                pending.append(raw)
        row["expect"] = sample()
        rows.append(row)

    edge(1, 0, 0, 0)
    for word in range(1 << width):
        if word and word % 7 == 0:
            edge(0, 1, word, 0)
        edge(0, 1, word, 1)
        if word % 13 == 0:
            edge(0, 0, word, 1)
    edge(0, 0, 0, 1)
    edge(0, 1, 111, 0)
    edge(0, 1, 0, 0)
    edge(1, 0, 0, 1)
    edge(0, 0, 0, 0)
    assert seen == set(range(1 << width))
    return Case("report", {}, {}, inputs, outputs, {}, rows)


FAULTS = {
    "shape": ("terminal", "Slots[2, 3]", "Slots[3, 2]"),
    "order": ("terminal", "tag: uint[4], route: Route", "route: Route, tag: uint[4]"),
    "enum": ("terminal", "Shelf, Truck", "Truck, Shelf"),
    "reverse": ("rack", "zone: uint[2], deny: bit", "deny: bit, zone: uint[2]"),
    "raw": ("terminal", "out item: Move", "out item: uint[18]"),
    "swap": ("depot", "connect p.b -> w\n        connect q.b -> e", "connect p.b -> e\n        connect q.b -> w"),
}
