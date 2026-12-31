"""Generate held requests; cycle through lane numbers and track serial line transitions."""
from collections import Counter, deque
from random import Random

from experiments.stage78lang.replay import require


def encode(nibble, initial):
    level, pattern = initial, 0
    for bit in range(4):
        if not nibble & (1 << bit):
            level = 1 - level
        pattern |= level << bit
    return pattern


def decode(levels):
    # Each pair of equal adjacent levels decodes as 1, starting at idle low.
    previous = 0
    for pattern in levels:
        word = 0
        for index in range(4):
            current = (pattern >> index) & 1
            word |= int(previous == current) << index
            previous = current
        yield word


def workload(n, *, join, public=False):
    inputs = dict(clk=1, rst=1, online=1, offered=n, words=n*4, tails=n, more=n,
                  ready=1, permit=1)
    outputs = dict(grant=n, accepted=n, levels=4, flagged=1, ending=1, phase=1)
    rows, counts = [], Counter()
    waiting = {}
    skipped = [0] * n
    owner, cursor = None, 0
    packet, patterns = [], []

    def observe(online, ready, permit):
        lane = owner
        if lane is None:
            candidates = [(cursor + offset) % n for offset in range(n)]
            lane = next((i for i in candidates if i in waiting), None)
        phase = patterns[-1] >> 3 if patterns else 0
        if not online or lane not in waiting:
            return None, dict(grant=0, accepted=0, levels=0, flagged=0, ending=0, phase=phase)
        word, tail, more = waiting[lane]
        ending = tail and not (join and more)
        accepted = ready and (not ending or permit)
        return lane, dict(grant=1 << lane, accepted=(1 << lane) if accepted else 0,
                          levels=encode(word, phase), flagged=more, ending=int(ending), phase=phase)

    def tick(new=None, *, ready=1, permit=1, reset=0):
        nonlocal cursor, owner
        if new:
            require(not waiting.keys() & new.keys(), "changed stalled request")
            waiting.update(new)
            counts["offered"] += len(new)
        online = 1 - reset
        # Invalid lanes carry nonzero values to expose spurious grants.
        pins = dict(rst=reset, online=online, offered=sum(1 << i for i in waiting),
                    words=sum(waiting.get(i, (13,))[0] << (4*i) for i in range(n)),
                    tails=sum(waiting.get(i, (0, 1))[1] << i for i in range(n)),
                    more=sum(waiting.get(i, (0, 0, 1))[2] << i for i in range(n)),
                    ready=ready, permit=permit)
        lane, before = observe(online, ready, permit)
        if reset:
            counts["cancelled"] += len(waiting)
            counts["reset_prefix"] += len(packet)
            require(list(decode(patterns)) == packet, "incorrect prefix")
            packet.clear()
            patterns.clear()
            owner, cursor = None, 0
            skipped[:] = [0] * n
        elif lane is None:
            counts["contested_gap"] += int(owner is not None and bool(waiting))
        elif not before["accepted"]:
            counts["first_blocked"] += int(owner is None)
            counts["tail_blocked"] += before["ending"]
            owner = lane
        else:
            word, tail, more = waiting[lane]
            packet.append(word)
            patterns.append(before["levels"])
            skipped[lane] = 0
            counts["accepted"] += 1
            if before["ending"]:
                require(list(decode(patterns)) == packet, "incorrect decoded packet")
                counts["packets"] += 1
                counts["complete_words"] += len(packet)
                counts["singles"] += int(len(packet) == 1)
                packet.clear()
                patterns.clear()
                cursor, owner = (lane+1) % n, None
                for other in waiting.keys() - {lane}:
                    skipped[other] += 1
                    require(skipped[other] < n, "skipped a full round")
                    counts["max_skipped"] = max(counts["max_skipped"], skipped[other])
            else:
                owner = lane
                if tail and more:
                    counts["joined"] += 1
                    counts["joined_without_permit"] += 1 - permit
        # The same pins are still driven immediately after this edge.
        _, after = observe(online, ready, permit)
        row = dict(inputs=pins, expect=after)
        if rows:
            row["before"] = before
        rows.append(row)
        if reset:
            waiting.clear()
        elif before["accepted"]:
            del waiting[lane]

    tick(reset=1)
    if public:
        tick({0: (7, 1, 1), 1: (5, 1, 0)}, permit=0)
        tick()
        tick({0: (15, 1, 1)}, ready=0)
        tick()
        tick({0: (8, 1, 0)}, permit=0)
        tick()
        tick()
        return inputs, outputs, rows, counts

    # A later arrival cannot displace a blocked head, even across a gap.
    tick({n-1: (7, 0, 0)}, ready=0)
    tick({0: (0, 1, 0)}, ready=0)
    tick()
    tick()
    tick({n-1: (15, 1, 0)}, permit=0)
    tick()
    tick()
    tick(reset=1)
    if join:
        tick({0: (11, 1, 1), 1: (2, 1, 0)}, permit=0)
        tick({0: (15, 1, 1)})
        tick()
        tick({0: (7, 1, 0)}, ready=0)
        tick(permit=0)
        tick()
        tick()
    # Missing tail: no forced preemption or discard until reset.
    tick({0: (1, 0, 0)})
    for _ in range(17):
        tick({1: (6, 1, 0)} if not waiting else {})
        require(not rows[-1]["before"]["grant"], "lost owner")
    tick(reset=1)
    for index in range(8*n):
        tick({i: ((index+i) % 16, 1, 0) for i in range(n) if i not in waiting})
        require(rows[-1]["before"]["accepted"] == 1 << (index % n), "full-load rotation")
    counts["full_rate"] = 8*n
    tick(reset=1)

    # Finite backlogs: run to empty, including any outstanding owner.
    rng = Random(8150+n)
    sources = [deque() for _ in range(n)]
    for queue in sources:
        for _ in range(11):
            for segment in range(rng.randint(0, 2), -1, -1):
                for index in range(rng.randint(0, 3), -1, -1):
                    queue.append((rng.randrange(16), int(index == 0), int(segment != 0)))
    while waiting or any(sources):
        offered = {i: q.popleft() for i, q in enumerate(sources)
                   if q and i not in waiting and rng.randrange(3)}
        tick(offered, ready=int(rng.randrange(4) != 0), permit=rng.randrange(2))
        require(len(rows) < 2000, "failed to drain")
    tick()
    require(not packet and owner is None, "missing end of final packet")
    require(counts["offered"] == counts["accepted"] + counts["cancelled"], counts)
    require(counts["accepted"] == counts["complete_words"] + counts["reset_prefix"], counts)
    require(counts["max_skipped"] == n-1 and counts["singles"] and counts["first_blocked"]
            and counts["tail_blocked"] and counts["contested_gap"] >= 17, counts)
    if join:
        require(counts["joined_without_permit"] > 0, counts)
    return inputs, outputs, rows, counts
