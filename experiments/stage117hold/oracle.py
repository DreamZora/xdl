"""External tickets, a reserved offer and per-reader debts. No DUT signals schedule arrivals."""
from collections import Counter
from random import Random

from experiments.stage78lang import require, word

SHAPES = ((1, 1), (3, 5), (5, 3), (9, 5))
SINKS = (0, 1)


def ports(top, a, b):
    pins = dict(clk=1, rst=1, active=1, va=1, a=a, vb=1, b=b, vc=1)
    if top == "station":
        pins.update(c=a+b, take=2)
        return pins, dict(ra=1, rb=1, rc=1, queued=1, second=1,
                          visible=2, first_word=a+b+1, other_word=a+b+1)
    require(top == "scheduler", top)
    pins.update(c=a, vd=1, d=b, take=1)
    return pins, dict(ra=1, rb=1, rc=1, rd=1, valid=1, second=1, ticket=a+b)


def sequence(rng, station):
    """Each arrival bit introduces an offer only if its source has no outstanding offer."""
    full = 7 if station else 15
    both = 3 if station else 1
    yield 1, full, both
    yield 0, 1, both                 # half accepted, then cancelled
    yield 1, 0, 0
    yield 0, 12, 0                  # only the second source can become ready
    yield 0, 15, 0                  # left pair arrives behind it
    yield 0, 15, 0
    yield 0, 15, both
    for _ in range(21):
        yield 0, full, both
    if station:
        for mask in [1, 1, 0, 2, 2, 3, 1]:
            yield 0, full, mask
    yield 1, full, both
    for i in range(384):
        yield int(i in (21, 52, 134, 135, 207, 279, 313)), rng.getrandbits(4), rng.randint(0, both)
    # End with independent replacements of A and B followed by an ordinary drain.
    yield 1, 0, both
    for offers in (1, 2, 1, 2, 0, 0, 0):
        yield 0, offers, both


def trace(top, a, b, *, numbered=False):
    station = top == "station"
    inputs, outputs = ports(top, a, b)
    rng = Random(117_300 + 256 * a + b)
    halves = "ab" if station else "abcd"
    sources = "abc" if station else halves
    offer = {}
    slots = {}
    debt = {}
    preferred, reserved = 0, None
    counts = Counter()
    rows = []
    previous_loser = None

    def observe():
        if rst:
            return {k: 0 for k in outputs}, None, None, False
        choices = {}
        for index, (x, y) in enumerate(zip(halves[::2], halves[1::2])):
            if x in slots and y in slots:
                choices[index] = (slots[x] << b) + slots[y]
        # The pins are still driven after an edge, even if the producer's
        # obligation was just discharged. This path has no input register.
        if station and driven["vc"]:
            choices[1] = driven["c"]
        if reserved is not None:
            require(reserved in choices, "producer withdrew a reserved offer")
            pick = reserved
        else:
            pick = preferred if preferred in choices else next(iter(choices), None)
        space = all(take & (1 << i) for i in debt) if station else bool(take)
        sent = pick if space else None
        pins = {f"r{x}": int(x not in slots or sent == i//2) for i, x in enumerate(halves)}
        pins["second"] = int(pick == 1)
        if station:
            pins.update(rc=int(space and pick != 0), queued=int(sent is not None),
                        visible=sum(1 << i for i in debt), first_word=debt.get(0, 0),
                        other_word=debt.get(1, 0))
        else:
            pins.update(valid=int(pick is not None), ticket=choices.get(pick, 0))
        packet = ((pick << (a+b)) + choices[pick]) if sent is not None else None
        return pins, pick, packet, len(choices) == 2

    def sample(level, values):
        rows.append((dict(driven, clk=level), {k: word(values[k], w) for k, w in outputs.items()}))

    for cycle, (rst, issue, take) in enumerate(sequence(rng, station), 1):
        driven = dict(rst=rst, active=1-rst, take=take)
        for i, x in enumerate(sources):
            raw = rng.getrandbits(inputs[x])
            if numbered and x in ("a", "c"):
                # A and C use distinct origin tags. Both carry the arrival number.
                require(station and cycle < (1 << a), cycle)
                raw = cycle if x == "a" else (cycle << b) | (raw % (1 << b))
            if issue >> i & 1:
                offer.setdefault(x, raw)
            driven[x] = offer.get(x, raw)
            driven["v"+x] = int(x in offer)
        before, pick, packet, both = observe()
        sample(0, before)
        if rst:
            for x in slots:
                counts["cancel_"+x] += 1
            for i in debt:
                counts[f"cancel_sink_{i}"] += 1
            offer.clear()
            slots.clear()
            debt.clear()
            preferred, reserved = 0, None
            previous_loser = None
        else:
            for i in list(debt):
                if take >> i & 1:
                    del debt[i]
                    counts[f"reader_{i}"] += 1
            if both and reserved is not None:
                counts["locked_contention"] += 1
            if packet is not None:
                if previous_loser is not None:
                    require(previous_loser == pick, "two services while another source waited")
                    counts["bounded_wait"] += 1
                previous_loser = 1-pick if both else None
                counts[f"served_{pick}"] += 1
                if not station or pick == 0:
                    for x in halves[2*pick:2*pick+2]:
                        del slots[x]
                        if x in offer:
                            counts["replaced"] += 1
                preferred, reserved = 1-pick, None
                if station:
                    require(not debt, "overwrote an undispatched copy")
                    debt.update({i: packet for i in SINKS})
            elif pick is not None:
                reserved = pick
                counts["stalled"] += 1
            for x in sources:
                if x in offer and before["r"+x]:
                    counts["accepted_"+x] += 1
                    item = offer.pop(x)
                    if x in halves:
                        require(x not in slots, "double accept")
                        slots[x] = item
        for i, x in enumerate(halves):
            require(counts["accepted_"+x] == counts["cancel_"+x] + counts[f"served_{i//2}"]
                    + (x in slots), ("unbalanced halves", x, cycle))
        if station:
            require(counts["accepted_c"] == counts["served_1"], "direct path dropped")
            for i in SINKS:
                require(counts[f"reader_{i}"] + counts[f"cancel_sink_{i}"] + (i in debt)
                        == counts["served_0"] + counts["served_1"], (i, cycle))
        sample(1, observe()[0])
    require(not (offer or slots or debt), "not drained")
    for name in ("served_0", "served_1", "locked_contention", "bounded_wait", "cancel_a", "replaced", "stalled"):
        require(counts[name] > 0, (name, top, a, b))
    if station:
        require(counts["cancel_sink_0"] and counts["cancel_sink_1"], "no cancelled deliveries")
    return rows, dict(cycles=len(rows)//2, **dict(sorted(counts.items())))
