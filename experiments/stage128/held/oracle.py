"""Observation by admission time, queue capacity and earliest dispatch."""
from random import Random

from experiments.constant_math.hold.fixtures import Case
from experiments.stage39c import require


def stimuli(w):
    rng = Random(12800 + w)

    def offer(clear=1):
        return dict(offer=1, clear=clear, ticket=rng.getrandbits(w), bay=rng.randrange(3),
                    reject=rng.getrandbits(1), rst=0)

    idle = dict(offer=0, clear=1, ticket=0, bay=0, reject=0, rst=0)
    blocked = idle | dict(clear=0)
    reset = blocked | dict(rst=1)
    # Common admissions: compare transactions even when stalls alter their latency.
    yield from [reset, offer(), idle, idle, offer() | dict(ticket=0, bay=2, reject=0),
                offer() | dict(ticket=(1 << w) - 1, reject=1),
                blocked, blocked, blocked, idle, idle]
    for burst in range(12):
        yield offer()
        yield offer()
        item = offer()
        for _ in range(burst % 4):
            yield item | dict(clear=0)
        yield item
        for _ in range(burst % 3):
            yield offer()
        yield idle
        yield idle
        if burst % 4 == 3:
            yield offer(clear=0)
            yield blocked
            yield reset
            yield reset


def model(w, mode):
    capacity = 1 if mode == "old" else 2
    queue = []
    rows, accepted, committed, cancelled = [], [], [], []

    def pins(tick, clear):
        visible = bool(queue) and queue[0][0] <= tick
        commit = visible and clear
        tag, bay = queue[0][1] if visible else (0, 0)
        return dict(ready=int(len(queue) < capacity or commit), shown=int(visible),
                    commit=int(commit), receipt=tag, chute=bay)

    for i, p in enumerate(stimuli(w), 1):
        before = pins(i, p["clear"])
        if p["rst"]:
            cancelled.extend(item for _, item in queue)
            queue.clear()
        else:
            if before["commit"]:
                _, item = queue.pop(0)
                committed.append((i, item))
            if before["ready"] and p["offer"]:
                item = (p["ticket"], 3 if p["reject"] else p["bay"])
                accepted.append((i, item))
                # Inject the draft's priority inversion when two parcels
                # compete for the next display slot.
                if mode == "draft" and queue and (before["commit"] or queue[0][0] > i):
                    item, queue[0] = queue[0][1], (i + 1, item)
                queue.append((i + capacity, item))
        row = dict(inputs=p, expect=pins(i + 1, p["clear"]))
        if i != 1:
            row["before"] = before
        rows.append(row)
    require(not queue and len(accepted) == len(committed) + len(cancelled), mode)
    case = Case("sorter", dict(W=w), {},
                dict(rst=1, offer=1, ticket=w, bay=2, reject=1, clear=1),
                dict(ready=1, shown=1, commit=1, receipt=w, chute=2), {}, rows)
    return case, accepted, committed, cancelled


def expectations(w):
    old, admitted, writes, dropped = model(w, "old")
    fixed, accepted, repaired, cancelled = model(w, "fixed")
    draft, taken, faulty, flushed = model(w, "draft")
    require(admitted == accepted == taken and dropped == cancelled == flushed, w)
    require([v for _, v in writes] == [v for _, v in repaired], w)
    require([n for n, _ in repaired] == [n for n, _ in faulty], w)
    require({b-a for (a, _), (b, _) in zip(writes, repaired)} >= {1, 4}, w)
    require(writes[1:3] == [(6, (0, 2)), (10, ((1 << w)-1, 3))] and
            faulty[1:3] == [(10, writes[2][1]), (11, writes[1][1])], w)
    summary = dict(width=w, cycles=len(old.rows), accepted=len(admitted), cancelled=len(dropped),
                   commits=len(writes), old=writes[:3], draft=faulty[:3], fixed=repaired[:3])
    return dict(old=old, draft=draft, fixed=fixed), summary
