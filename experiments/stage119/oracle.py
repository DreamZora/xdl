"""Model a single logical table, not the replicated or mux implementations."""
from collections import Counter
from itertools import product
from random import Random

from experiments.rtl_map.audit import require


def dimensions(readers, width, depth):
    address = max(1, (depth - 1).bit_length())
    return dict(rst=1, re=readers, raddr=readers * address, we=1, waddr=address,
                wdata=width, mask=width)


def transactions(r, w, d):
    """Generate addresses as lists. Packing happens only at the pin boundary."""
    maximum = (1 << w) - 1
    enabled = (1 << r) - 1
    limit = 1 << max(1, (d - 1).bit_length())
    zero = [0] * r
    # At reset a coincident write must not initialize these cells.
    yield 1, enabled, zero, 1, 0, maximum, maximum
    yield 0, enabled, zero, 0, 0, 0, 0
    yield 0, enabled, zero, 1, 0, maximum, maximum // 3
    yield 0, 0, zero, 1, 0, maximum, maximum
    yield 0, 1, zero, 0, 0, 0, 0
    for address in range(d):
        yield 0, 0, zero, 1, address, (67 * address + 11) & maximum, maximum
    # Each port individually collides, holds the result during a different
    # write, then reads another word. Check every port after a reset.
    for i in range(r):
        row = i % d
        addrs = [(j + 1) % d if j != i else row for j in range(r)]
        yield 0, enabled, addrs, 1, row, maximum, maximum // 3
        yield 0, enabled ^ (1 << i), zero, 1, row, 0, maximum
        yield 0, enabled, addrs, 0, row, 0, 0
    if limit != d:
        yield 0, enabled, [d] * r, 1, d, maximum, maximum
    if (r, w, d) == (2, 3, 3):
        for al, ar, re, wr, mask in product(range(4), range(4), range(4), range(4), range(8)):
            yield 0, re, [al, ar], 1, wr, (re + wr + al + ar) & maximum, mask
    seed = Random(119)
    for _ in range(150):
        yield (int(seed.randrange(17) == 0), seed.getrandbits(r),
               [seed.randrange(limit) for _ in range(r)], seed.getrandbits(1),
               seed.randrange(limit), seed.getrandbits(w), seed.getrandbits(w))
    yield 0, 0, zero, 1, 0, maximum, maximum
    yield 1, enabled, zero, 1, 0, 0, maximum
    for addr in range(d):
        yield 0, enabled, [(addr + i) % d for i in range(r)], 0, 0, 0, 0


def vectors(r, w, d, policy):
    """Lists of LSB-first ternary bits preserve individual uninitialized bits."""
    table = [[None] * w for _ in range(d)]
    result = [[None] * w for _ in range(r)]
    a = max(1, (d - 1).bit_length())
    stats = Counter()
    rows = []

    def sample():
        flat = [b for word in result for b in word]
        known = sum(1 << i for i, b in enumerate(flat) if b is not None)
        value = sum(1 << i for i, b in enumerate(flat) if b)
        return {"q": dict(known=known, value=value)}

    for rst, re, addr, we, wa, data, mask in transactions(r, w, d):
        pins = dict(rst=rst, re=re, raddr=sum(x << (a*i) for i, x in enumerate(addr)),
                    we=we, waddr=wa, wdata=data, mask=mask)
        before = sample()
        if rst:
            stats["reset"] += 1
            result = [[0] * w for _ in range(r)]
        else:
            old = table.copy()
            if we and wa < d:
                stats["accepted_writes"] += 1
                table[wa] = [(data >> b) & 1 if mask >> b & 1 else old[wa][b] for b in range(w)]
            elif we:
                stats["invalid_writes"] += 1
            for i, ra in enumerate(addr):
                if not (re >> i & 1):
                    stats["held_reads"] += 1
                elif ra >= d:
                    stats["invalid_reads"] += 1
                    result[i] = [0] * w
                else:
                    stats["reads"] += 1
                    if we and ra == wa:
                        stats["collisions"] += 1
                        if 0 < mask < (1 << w) - 1:
                            stats["partial_collisions"] += 1
                    result[i] = (old if policy == 1 else table)[ra]
        after = sample()
        if after["q"]["known"] != (1 << (w*r)) - 1:
            stats["uninitialized_output"] += 1
        rows.append(dict(inputs=pins, before=before, after=after))
    require(stats["collisions"] and stats["uninitialized_output"] and stats["held_reads"], stats)
    if w > 1:
        require(stats["partial_collisions"] > 0, stats)
    return rows, dict(stats)


def arbitration():
    """Two queued sources hold their request until the table actually accepts it."""
    table = [0] * 4
    output = 0
    last_winner = 1
    stats = Counter()
    rows = []

    def cycle(offers, raddr=(0, 0), rst=0, re=3):
        nonlocal output, last_winner
        real = [i for i, v in enumerate(offers) if v is not None]
        primary = [i for i in real if i != last_winner] or real
        won = primary[0] if primary else None
        if len(real) == 2:
            stats["same" if offers[0][0] == offers[1][0] else "different"] += 1
        words = [item or (0, 0, 0) for item in offers]

        def pair(idx, width):
            return words[0][idx] | words[1][idx] << width

        pins = dict(rst=rst, re=re, raddr=raddr[0] + 4 * raddr[1],
                    requests=sum(1 << i for i in real),
                    addresses=pair(0, 2), data=pair(1, 8), masks=pair(2, 8))
        grant = 0 if won is None else 1 << won

        def capture(value):
            return dict(grant=dict(known=3, value=value), q=dict(known=65535, value=output))

        before = capture(grant) if rows else None
        if rst:
            output, last_winner = 0, 1
        else:
            if won is not None:
                last_winner = won
                wa, value, mask = words[won]
                table[wa] = (table[wa] & ~mask) | (value & mask)
                stats["a" if won == 0 else "b"] += 1
            for i, addr in enumerate(raddr):
                if re & (1 << i):
                    shift = 8 * i
                    output = (output & ~(255 << shift)) | (table[addr] << shift)
        # Observe the new priority with the same requests still on the pins.
        after = 1 << (1-last_winner) if len(real) == 2 else grant
        rows.append(dict(inputs=pins, before=before, after=capture(after)))
        return won

    cycle([None, None], rst=1)
    for addr in range(4):
        cycle([(addr, addr+1, 255), None], re=0)
    cycle([None, None], rst=1)
    rng = Random(729)
    queues = [[(i % 4, rng.randrange(256), rng.randrange(256)) for i in range(89)],
              [(i % 4, rng.randrange(256), rng.randrange(256)) for i in range(93)]]
    while any(queues):
        offers = [q[0] if q else None for q in queues]
        read = [offer[0] if offer else 0 for offer in offers]
        i = cycle(offers, read)
        queues[i].pop(0)
    for i in (0, 2):
        cycle([None, None], [i, i+1])
    require(stats["a"] == stats["b"] == 93 and stats["same"] and stats["different"], stats)
    return rows, dict(stats)
