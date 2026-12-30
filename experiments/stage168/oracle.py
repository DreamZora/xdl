"""Drive independent senders; schedule their service in cyclic order."""
from collections import Counter, deque
from random import Random

from experiments.rtl_map.audit import require


def suite(top, n, w, kind):
    require(kind in ("group", "item", "tails"), kind)
    frame = top == "frame"
    require(frame or top == "writeback", top)
    if frame:
        inputs = dict(clk=1, rst=1, samples=n * w, valid=n, last=n, take=1)
        outputs = dict(ready=n, grant=n, sample=w, active=1, final_item=1, frame_sum=w)
    else:
        inputs = dict(clk=1, rst=1, writes=n * (w + 2), valid=n, last=n, take=1)
        outputs = dict(ready=n, grant=n, addr=2, word=w, active=1, final_item=1,
                       storage=4 * w)

    mask = (1 << w) - 1
    bits = w if frame else w + 2
    lanes = (1 << n) - 1
    high = 1 << (n - 1)
    traffic = Random(168)
    payload = Random(1680)
    rows = []
    counts = Counter(skipped_max=0)
    offers = {}
    unfinished = set()
    order = deque(range(n))
    skipped = [0] * n
    owner = None
    total = 0
    words = [0] * 4

    def observe(take):
        source = owner if owner is not None else next((i for i in order if i in offers), None)
        grant = 1 << source if source in offers else 0
        value, tail = offers.get(source, (0, 0))
        pins = dict(ready=grant if take else 0, grant=grant)
        if frame:
            pins.update(sample=value, active=int(bool(grant)), final_item=tail,
                        frame_sum=(total + value) & mask if tail else 0)
        else:
            pins.update(addr=value >> w, word=value & mask, active=int(bool(grant)),
                        final_item=tail, storage=sum(x << (i * w) for i, x in enumerate(words)))
        return source, pins

    def step(arrivals, endings, take=1, rst=0, word=None):
        nonlocal owner, total
        for i in range(n):
            if i not in offers and arrivals & (1 << i):
                value = payload.getrandbits(w) if word is None else word
                if not frame:
                    value |= payload.randrange(4) << w
                offers[i] = (value, int(kind == "tails" or bool(endings & (1 << i))))
                counts["offered"] += 1
        # Invalid lanes drive all ones: a bubble must neither leak data nor end a group.
        valid = sum(1 << i for i in offers)
        last = (lanes ^ valid) | sum(tail << i for i, (_, tail) in offers.items())
        packed = sum(offers.get(i, ((1 << bits) - 1, 1))[0] << (i * bits) for i in range(n))
        data = {"samples" if frame else "writes": packed}
        row = dict(inputs=dict(rst=rst, **data, valid=valid, last=last, take=take))
        source, before = observe(take)
        if rows:
            row["before"] = before
        if rst:
            counts["cancelled"] += len(offers)
            order.clear()
            order.extend(range(n))
            owner = None
            skipped[:] = [0] * n
            unfinished.clear()
            words[:] = [0] * 4
            total = 0
        elif source not in offers:
            counts["gaps"] += int(owner is not None)
        elif not take:
            owner = source
            counts["stalled_tails"] += before["final_item"]
        else:
            value, tail = offers[source]
            counts["delivered"] += 1
            counts["tails"] += tail
            if frame:
                total = 0 if tail else (total + value) & mask
            else:
                words[value >> w] = value & mask
            if tail:
                unfinished.discard(source)
            else:
                unfinished.add(source)
            skipped[source] = 0
            if tail or kind == "item":
                owner = None
                order.rotate(-order.index(source) - 1)
                # Count completed turns of other sources, not cycles or beats.
                for i in offers:
                    if i != source:
                        skipped[i] += 1
                        counts["skipped_max"] = max(counts["skipped_max"], skipped[i])
                        require(skipped[i] < n, (i, skipped, len(rows)))
            else:
                owner = source
        # Sample the new state before the senders can change any pins.
        row["expect"] = observe(take)[1]
        rows.append(row)
        if rst:
            offers.clear()
        elif before["ready"]:
            del offers[source]

    # Stall the last lane, add earlier competitors, accept its first beat,
    # insert a bubble, then stall its wrapping tail before rotating.
    step(0, 0, rst=1)
    step(high, 0, take=0, word=mask)
    step(lanes, lanes, take=0)
    step(0, 0)
    step(0, 0)
    step(high, high, take=0, word=min(2, mask))
    step(0, 0, take=0)
    step(0, 0)
    step(lanes, lanes)
    step(0, 0, rst=1)

    # A missing tail must not time out. Reset with a held offer and take high.
    step(high, 0)
    for _ in range(2 * n + 5):
        step(lanes, lanes ^ high)
    step(lanes, lanes ^ high, take=0)
    step(0, 0, rst=1)

    start = counts["delivered"]
    counts["full_cycles"] = 32
    for t in range(counts["full_cycles"]):
        step(lanes, lanes if t % 3 else 0)
    counts["full_delivered"] = counts["delivered"] - start
    require(counts["full_delivered"] == counts["full_cycles"], counts)
    require(counts["skipped_max"] == n - 1, counts)

    for _ in range(144):
        step(traffic.getrandbits(n), traffic.getrandbits(n), traffic.getrandbits(1))
    # Each source can owe its pending beat and at most one closing beat.
    for _ in range(2 * n):
        if not offers and not unfinished:
            break
        step(sum(1 << i for i in unfinished), lanes)
    require(not offers and not unfinished and owner is None, (offers, unfinished, owner))
    step(0, 0)
    require(counts["offered"] == counts["delivered"] + counts["cancelled"], counts)
    require(counts["stalled_tails"] and counts["cancelled"], counts)
    require(bool(counts["gaps"]) == (kind == "group"), counts)
    return inputs, outputs, rows, dict(counts)
