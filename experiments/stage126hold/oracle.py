"""Independent pre-edge transfers and per-reader accounting, in integers."""
from collections import deque
from random import Random

from experiments.constant_math.hold.fixtures import Case


def workload(name):
    pairing = name == "observatory"
    top = "observatory" if pairing else "charge"
    rng = Random(126031 if pairing else 126041)
    width = {"observatory": 22, "initial": 8, "upgrade": 11}[name]
    sources = dict(alpha=13, beta=13, epoch=9) if pairing else dict(fast=width, slow=width)
    readers = ("archive", "screen") if pairing else ("billing", "upkeep")
    resets = (1, 20, 96, 210, 404, 580) if pairing else (1, 20, 96, 210, 300)
    finish = 620 if pairing else resets[-1] + (1 << width) + 12
    depth = 3 if pairing else 2
    inputs = dict(rst=1, stop=2)
    outputs = dict(used=2)
    for port, bits in sources.items():
        inputs[port+"_valid"] = 1
        inputs[port+"_data"] = bits
        outputs[port+"_ready"] = 1
    for port in readers:
        inputs[port+"_ready"] = 1
        outputs[port+"_valid"] = 1
        outputs[port+"_data"] = width
    if name == "upgrade":
        outputs["alert"] = 1

    sent = {s: dict(accepted=0, issued=0, cancelled=0, stalled=0) for s in sources}
    read = {s: dict(delivered=0, cancelled=0, stalled=0) for s in readers}
    due = {s: deque() for s in readers}
    tail = {s: [] for s in readers}
    offers = dict.fromkeys(sources)
    slots = dict.fromkeys(sources)
    first, second = list(sources)[:2]
    order = [first, second]
    fifo = deque()
    pipe = [None, None]
    copies = dict.fromkeys(readers)
    stats = dict(issued=0, fifo_exchange=0, broadcast_exchange=0)
    if pairing:
        # Include a valid all-zero pair. Give the two sites disjoint serials.
        tests = dict(alpha=deque(range(10)), beta=deque(range(4096, 4106)), epoch=deque(range(20)))
    else:
        tests = {s: deque(range(i, 1 << width, 2)) for i, s in enumerate(sources)}

    def sample():
        # Walk backward from each reader; an empty stage can accept even if its
        # successor is blocked. A stopped stage can still retire its old word.
        y = dict(used=len(fifo))
        free = True
        for r in readers:
            y[r+"_valid"] = int(copies[r] is not None)
            y[r+"_data"] = copies[r] or 0
            if copies[r] is not None and not x[r+"_ready"]:
                free = False
        if name == "upgrade":
            item = copies["upkeep"] or 0
            y["alert"] = int(item % 128 >= 64 + 33)
        shift = not (x["stop"] & 2) and (free or pipe[1] is None)
        pop = not (x["stop"] & 1) and (shift or pipe[0] is None)
        grant = next((s for s in order if slots[s] is not None), None)
        issue = grant is not None and (len(fifo) < depth or pop)
        if pairing and slots["epoch"] is None:
            issue = False
        for s in sources:
            y[s+"_ready"] = int(slots[s] is None or (issue and s in (grant, "epoch")))
        return y, free, shift, pop, grant, issue

    rows = []
    for n in range(1, finish + 1):
        drain = n > resets[-1]
        x = dict(rst=int(n in resets))
        if drain:
            x["stop"] = 0
            takes = (1, 1)
        elif n <= 32:
            x["stop"] = int(n == 15) + 2 * int(n == 16)
            takes = (int(n % 4 != 1), int(n >= 12 and n % 4 != 2))
        else:
            x["stop"] = rng.choice([0, 0, 0, 1, 2, 3])
            takes = (rng.randrange(2), rng.randrange(2))
        for r, take in zip(readers, takes):
            x[r+"_ready"] = take
        for s, bits in sources.items():
            if offers[s] is None:
                if drain and tests[s]:
                    offers[s] = tests[s].popleft()
                elif not drain and (n <= 32 or rng.randrange(2)):
                    offers[s] = rng.randrange(1 << bits)
            x[s+"_valid"] = int(offers[s] is not None)
            x[s+"_data"] = offers[s] or 0

        before, free, shift, pop, grant, issue = sample()
        row = dict(inputs=x)
        if rows:
            row["before"] = before
        if x["rst"]:
            for s in sources:
                sent[s]["cancelled"] += int(slots[s] is not None)
                slots[s] = offers[s] = None
            order = [first, second]
            fifo.clear()
            pipe = [None, None]
            for r in readers:
                read[r]["cancelled"] += len(due[r])
                due[r].clear()
                copies[r] = None
        else:
            stats["fifo_exchange"] += int(issue and len(fifo) == depth)
            stats["broadcast_exchange"] += int(free and pipe[1] is not None and
                                               any(v is not None for v in copies.values()))
            for r in readers:
                if copies[r] is None:
                    continue
                if x[r+"_ready"]:
                    value = due[r].popleft()
                    assert value == copies[r]
                    if drain:
                        tail[r].append(value)
                    read[r]["delivered"] += 1
                    copies[r] = None
                else:
                    read[r]["stalled"] += 1
            if free:
                copies = dict.fromkeys(readers, pipe[1])
                pipe[1] = None
            if shift:
                pipe[1], pipe[0] = pipe[0], None
            if pop and fifo:
                pipe[0] = fifo.popleft()
            if grant is not None:
                # A losing contender may not take a stalled grant.
                other = first if grant == second else second
                order = [other, grant] if issue else [grant, other]
            if issue:
                value = slots[grant]
                if pairing:
                    value += slots["epoch"] << 13
                    slots["epoch"] = None
                    sent["epoch"]["issued"] += 1
                slots[grant] = None
                sent[grant]["issued"] += 1
                stats["issued"] += 1
                fifo.append(value)
                for r in readers:
                    due[r].append(value)
            for s in sources:
                if offers[s] is None:
                    continue
                if before[s+"_ready"]:
                    slots[s], offers[s] = offers[s], None
                    sent[s]["accepted"] += 1
                else:
                    sent[s]["stalled"] += 1
        row["expect"] = sample()[0]
        rows.append(row)

    assert all(stats.values()) and not any(tests.values())
    for s, counts in sent.items():
        assert offers[s] is slots[s] is None
        assert counts["accepted"] == counts["issued"] + counts["cancelled"]
    assert stats["issued"] == sent[first]["issued"] + sent[second]["issued"]
    if pairing:
        assert stats["issued"] == sent["epoch"]["issued"]
    for r, counts in read.items():
        assert not due[r] and all(counts.values())
        assert stats["issued"] == counts["delivered"] + counts["cancelled"]
        if pairing:
            assert tail[r] == [(i << 13) + (i % 2) * 4096 + i // 2 for i in range(20)]
        else:
            assert tail[r] == list(range(1 << width))
    stats.update(sources=sent, readers=read, drained_per_reader=len(tail[readers[0]]))
    return Case(top, {}, {}, inputs, outputs, {}, rows), stats
