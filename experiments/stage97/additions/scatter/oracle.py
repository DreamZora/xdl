"""Each lane owns a queue of accepted measurements and a queue of owed tuples."""

from random import Random

from experiments.stage78lang import require, word


SHAPES = ((1, 1), (2, 8), (3, 5), (5, 17))


def ports(n, w):
    return (dict(clk=1, rst=1, offered=n, samples=n*w, consuming=n),
            dict(allowed=n, group_valid=1, group_data=n*w, group_ready=1,
                 available=n, copies=n*n*w))


def pack(values, width):
    return sum(int(value) << (i * width) for i, value in enumerate(values))


def drive(n, w):
    """The offer mask starts new transfers, never retracts stalled ones."""
    all_lanes = (1 << n) - 1
    yield 1, 0, 0
    yield 0, 1, 0
    yield 1, all_lanes, all_lanes
    for i in range(n):
        yield 0, 1 << i, 0
    yield 0, all_lanes, 0
    for _ in range(12):
        yield 0, all_lanes, all_lanes >> 1
    yield 1, 0, all_lanes
    for _ in range(8):
        yield 0, all_lanes, all_lanes
    rng = Random(0x97 + n * 32 + w)
    for cycle in range(256):
        yield int(cycle in (101, 170)), rng.getrandbits(n), rng.getrandbits(n)


def trace(n, w):
    lanes = range(n)
    _, widths = ports(n, w)
    producer = [None] * n
    inbox = [[] for _ in lanes]
    owed = [[] for _ in lanes]
    accepted, delivered = [0] * n, [0] * n
    cancelled, discarded = [0] * n, [0] * n
    rows = []
    groups = replacements = partial_read = partial_input = 0
    rng = Random(0x971 + w)

    def observe(ready):
        valid = all(inbox)
        room = all(not owed[i] or ready >> i & 1 for i in lanes)
        allowed = [not inbox[i] or (valid and room) for i in lanes]
        group = pack((q[0] for q in inbox), w) if valid else 0
        return dict(allowed=pack(allowed, 1), group_valid=valid, group_data=group,
                    group_ready=room, available=pack(map(bool, owed), 1),
                    copies=pack((q[0] if q else 0 for q in owed), n*w))

    def bits(pins):
        return {k: word(v, widths[k]) for k, v in pins.items()}

    def sequence():
        yield from drive(n, w)
        # Finish a partial tuple even when some producers have stalled transfers.
        all_lanes = (1 << n) - 1
        for _ in range(5):
            missing = [not queue and any(inbox) for queue in inbox]
            yield 0, pack(missing, 1), all_lanes

    for rst, requests, ready in sequence():
        for i in lanes:
            if producer[i] is None and requests >> i & 1:
                producer[i] = rng.getrandbits(w)
        values = [token if token is not None else rng.getrandbits(w) for token in producer]
        offered = pack((token is not None for token in producer), 1)
        pins = dict(clk=0, rst=rst, offered=offered, samples=pack(values, w), consuming=ready)
        before = observe(ready)
        cold = {pin: "x" * width for pin, width in widths.items()}
        rows.append((pins, bits(before) if rows else cold))

        if rst:
            partial_read += int(any(owed) and not all(owed))
            partial_input += int(any(inbox) and not all(inbox))
            for i in lanes:
                cancelled[i] += len(inbox[i])
                discarded[i] += len(owed[i])
                inbox[i].clear()
                owed[i].clear()
                producer[i] = None
        else:
            passing = before["group_valid"] and before["group_ready"]
            replacements += int(passing and any(owed))
            for i in lanes:
                if owed[i] and ready >> i & 1:
                    owed[i].pop()
                    delivered[i] += 1
            if passing:
                packet = pack((q.pop() for q in inbox), w)
                groups += 1
                for q in owed:
                    q.append(packet)
            for i in lanes:
                if producer[i] is not None and not inbox[i]:
                    inbox[i].append(producer[i])
                    producer[i] = None
                    accepted[i] += 1
        for i in lanes:
            require(len(owed[i]) <= 1 and len(inbox[i]) <= 1, (n, i, "overflow"))
            require(accepted[i] == groups + len(inbox[i]) + cancelled[i], (n, i, "input loss"))
            require(groups == delivered[i] + len(owed[i]) + discarded[i], (n, i, "output loss"))
        rows.append((dict(pins, clk=1), bits(observe(ready))))

    require(not any(owed) and not any(inbox) and all(t is None for t in producer), "drain")
    require(replacements > 0 and (n == 1 or (partial_read and partial_input)), "coverage")
    return rows, dict(cycles=len(rows)//2, accepted=accepted, groups=groups, delivered=delivered,
                      cancelled_inputs=cancelled, cancelled_copies=discarded,
                      replaced=replacements, partial_in_reset=partial_input,
                      partial_out_reset=partial_read)
