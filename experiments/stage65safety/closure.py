"""Exhaust the reachable control graph and build its adversarial drain graph."""
from collections import Counter, deque
from functools import cache

from xumi_tools.coverage import require
from . import ACK, ARRIVED, CHOICES, COLS, CONFIRMED, FENCE, LINK, MASK, ONES, REQUEST

TX, RX, BOTH = 1, 2, 3
DRAIN = 2  # Only take asserted.


def flight(state):
    return ((state >> REQUEST) ^ (state >> ACK)) & 1


def delivered_all(state):
    return not (state & 3 or flight(state))


def complete(state):
    return not (state & (FENCE | 3)) and (state & LINK) in (0, LINK)


def trace(parents, state):
    steps = []
    while parents[state] is not None:
        state, *event = parents[state]
        steps.append(event)
    return steps[::-1]


def protocol(s, ds):
    # Each synchronizer samples its immediate predecessor from the old snapshot.
    for source, first in ((REQUEST, 3), (ACK, 6), (8, 18), (15, 11), (10, 20), (17, 13)):
        for q, d in ((source, first), (first, first+1)):
            require(ds[d] == (ONES if s >> q & 1 else 0), "synchronizer shift")
    for base, restart in ((8, COLS[2]), (15, COLS[3])):
        req, retry, _, _, peer, _, confirmed = [(s >> (base+j)) & 1 for j in range(7)]
        require(ds[base+2] == (ONES if peer else 0), "restart response")
        # Held requests clear only on confirmation and release. A pulse received
        # after request withdrawal but before response withdrawal must be saved.
        fresh = ONES if retry else restart
        issue = (restart if confirmed else ONES) if req else (0 if confirmed else fresh)
        defer = fresh if confirmed and not req else 0
        require(ds[base:base+2] == [issue, defer], "restart hold or retry")


def closure(circuit, check_protocol=True):
    todo, parents, drain = deque([0]), {0: None}, {}
    visits = Counter()
    while todo:
        s = todo.popleft()
        ds, (ready, pending, tx_busy, rx_busy) = circuit.evaluate(s)
        if check_protocol:
            protocol(s, ds)
        count = s & 3
        live = flight(s)
        visits["outstanding_"+str(count+live)] += 1
        visits["phase_"+str((s >> REQUEST) & 63)] += 1
        # req -> meta -> arrived -> ack -> meta -> confirmed. Only one wave at a time.
        changes = (s ^ (s >> 1)) & (LINK >> 1 & LINK)
        require(changes.bit_count() <= 1, "multiple changes in flight")
        for offset, busy in ((8, tx_busy), (15, rx_busy)):
            # Local request, retry, response and the two final synchronizer stages.
            require((busy & MASK) == (MASK if (s >> offset) & 0b1010111 else
                                      (0xf0f0 if offset == 8 else 0xff00)), "incorrect fence")
        waiting = ((s >> ARRIVED) ^ (s >> ACK)) & 1
        free = not (((s >> REQUEST) ^ (s >> CONFIRMED)) & 1)
        require((ready & MASK) == (MASK & ~tx_busy if count < 3 else 0), "incorrect ready")
        require((pending & MASK) == (MASK & ~rx_busy if waiting else 0), "incorrect pending")
        for i in CHOICES:
            sampled = sum(((bits >> i) & 1) << j for j, bits in enumerate(ds))
            push = (ready >> i) & i & 1
            give = (pending >> i) & (i >> 1) & 1
            # Check outgoing transfer solely from the actual flip on req.
            launch = ((sampled ^ s) >> REQUEST) & 1
            done = ((sampled ^ s) >> ACK) & 1
            if (launch != int(free and count and not (tx_busy >> i & 1))
                    or (sampled & 3) != count + push - launch):
                return dict(error="queue", trace=trace(parents, s)+[[i, TX]])
            if done != give or give > live:
                return dict(error="delivery", trace=trace(parents, s)+[[i, RX]])
            for clocks, mask in enumerate((0, *circuit.masks, -1)):
                new = s ^ ((sampled ^ s) & mask)
                accepted = push if clocks & TX else 0
                delivered = give if clocks & RX else 0
                require((new & 3) + flight(new) == count + live + accepted - delivered,
                        "work conservation")
                if new not in parents:
                    parents[new] = (s, i, clocks)
                    todo.append(new)
                if i == DRAIN:
                    drain.setdefault(s, []).append(new)
                visits["accepted"] += accepted
                visits["delivered"] += delivered
    return dict(parents=parents, drain=drain, visits=dict(visits))


def rounds(drain, s):
    """Exact successors for a minimal nonempty interval containing both clocks."""
    yield drain[s][BOTH], [BOTH]
    for first, last in ((TX, RX), (RX, TX)):
        seen = set()
        state = drain[s][first]
        path = [first]
        while state not in seen:
            seen.add(state)
            for end in (last, BOTH):
                yield drain[state][end], path+[end]
            state = drain[state][first]
            path.append(first)


def progress(graph, target=complete):
    parents, drain = graph["parents"], graph["drain"]
    # A nonempty fixed point under a whole fair round disproves recovery.
    for s in sorted(drain, key=lambda s: (s & 3) + flight(s), reverse=True):
        if not target(s) and drain[s][BOTH] == s:
            return dict(error="stuck", trace=trace(parents, s), state=s)

    active, choices = set(), {}

    @cache
    def rank(s):
        if target(s):
            require(all(map(target, drain[s])), "drain not absorbing")
            return 0
        require(s not in active, "nonterminal fair cycle")
        active.add(s)
        length, successor, edges = max((rank(n), n, p) for n, p in rounds(drain, s))
        active.remove(s)
        choices[s] = successor, edges
        return length + 1

    counts = Counter(rank(s) for s in drain)
    start = max(drain, key=rank)
    state, sequence = start, []
    while not target(state):
        state, edges = choices[state]
        sequence.append(edges)
    return dict(start=start, prefix=trace(parents, start), rounds=sequence,
                histogram={str(i): n for i, n in sorted(counts.items())}, worst=rank(start))
