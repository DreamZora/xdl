"""Check a timed single-operation contract against every reachable gate state."""
from collections import Counter, defaultdict, deque
from functools import cache

from xumi_tools.coverage import require
from ..stage65safety.closure import rounds, trace
from . import LEVELS, counts

TX, RX, BOTH = 1, 2, 3
OFFER, FREEZE, TAKE, LOST, GIVE_UP = 1, 2, 4, 8, 16
DRAIN = FREEZE | TAKE
AUTHORIZE = DRAIN | GIVE_UP

# Count required receiver/transmitter edges. This monitor never observes
# internal handshake bits, including the implementation's record of an effect.
PHASES = ("idle", "request_1", "request_2", "prepare", "execute", "publish",
          "reply_1", "reply_2", "withdraw", "withdraw_1", "withdraw_2",
          "lower", "return_1", "return_2", "uncertain_before", "uncertain_after")
CLOCK = (TX, RX, RX, RX, RX, RX, TX, TX, TX, RX, RX, RX, TX, TX, RX, RX)
PREPARE, EXECUTE, PUBLISH, REPLY, WAIT0, WAIT1 = 3, 4, 5, 6, 14, 15
START = (0, 0)


def observe(mode, phase, data):
    free = phase == 0
    lost = bool(data & LOST)
    waiting = phase in (WAIT0, WAIT1)
    return (free and not data & FREEZE, free and bool(data & FREEZE),
            phase == EXECUTE and not lost and bool(data & TAKE), waiting,
            waiting and mode == 3 and not lost and bool(data & GIVE_UP))


def advance(mode, phase, data, edges):
    if not edges & CLOCK[phase]:
        return phase
    if phase == 0:
        return int(bool(data & OFFER) and not data & FREEZE)
    if phase >= WAIT0:
        return REPLY if mode == 3 and data & GIVE_UP and not data & LOST else phase
    if PREPARE <= phase <= PUBLISH and data & LOST:
        if mode == 1:
            return PUBLISH if phase == PUBLISH else PREPARE
        return WAIT1 if phase == PUBLISH else WAIT0
    if phase == EXECUTE and not data & TAKE:
        return phase
    return (phase+1) % WAIT0


def reachable(adjacency):
    todo, seen = [START], {START}
    while todo:
        unseen = adjacency[todo.pop()] - seen
        todo.extend(unseen)
        seen.update(unseen)
    return seen


def close(circuit, mode):
    todo, parents = deque([START]), {START: None}
    planned = defaultdict(set)
    drains = {DRAIN: {}, AUTHORIZE: {}}
    visits = Counter()
    while todo:
        key = todo.popleft()
        q, phase = key
        serial, total = counts(q)
        for data, (observed, successors) in enumerate(circuit.table(q)):
            expected = observe(mode, phase, data)
            if observed != expected:
                mismatch = [pin for pin, got, want in zip(LEVELS, observed, expected, strict=True)
                            if got != want]
                return dict(error=mismatch, phase=PHASES[phase], trace=trace(parents, key)+[[data, BOTH]])
            ready, safe, effect, uncertain, abandoned = observed
            for edges, nxt in enumerate(successors):
                send = bool(edges & TX and ready and data & OFFER)
                apply = bool(edges & RX and effect)
                release = bool(edges & RX and abandoned)
                require(counts(nxt) == ((serial + send) % 8, (total + apply) % 8),
                        "counter differs from actual effect")
                require(not release or (uncertain and not apply), "invalid abandonment")
                require(not safe or nxt == q, "safe clearance changed gate state")
                step = (nxt, advance(mode, phase, data, edges))
                if step not in parents:
                    parents[step] = key, data, edges
                    todo.append(step)
                if safe or not (edges & RX and data & LOST):
                    planned[key].add(step)
                if data in drains:
                    drains[data].setdefault(key, []).append(step)
                visits["transitions"] += 1
                visits["serial_wrap"] += send and serial == 7
                visits["total_wrap"] += apply and total == 7
                visits["release_before"] += release and phase == WAIT0
                visits["release_after"] += release and phase == WAIT1
    legal = reachable(planned)
    require(all(p < WAIT0 for _, p in legal), "uncertainty after legal loss")
    require(visits["serial_wrap"] and visits["total_wrap"], "no counter wrap")
    require(visits["transitions"] == 128*len(parents), "incomplete transition count")
    histogram = Counter(PHASES[p] for _, p in parents)
    return dict(parents=parents, drains=drains,
                coverage=dict(states=len({q for q, _ in parents}), pairs=len(parents),
                              planned=len(legal), phases=dict(histogram), **visits))


def progress(graph, data):
    drain = graph["drains"][data]
    # With fixed inputs, explicitly isolate all unresolved absorbing states.
    stalled = {key for key, dest in drain.items() if key[1] and all(n == key for n in dest)}
    require(all(key[1] >= WAIT0 for key in stalled), "unexpected deadlock")
    active, choices = set(), {}

    @cache
    def rank(key):
        if not key[1]:
            require(all(n == key for n in drain[key]), "unsafe reentry after drain")
            return 0
        require(key not in active and key not in stalled, "fair cycle or reachable deadlock")
        active.add(key)
        best, successor, path = max((rank(n), n, path) for n, path in rounds(drain, key))
        active.remove(key)
        choices[key] = successor, path
        return best+1

    histogram = Counter(rank(k) for k in drain if k not in stalled)
    released = Counter(rank(k) for k in drain if k[1] >= WAIT0 and k not in stalled)
    start = max((k for k in drain if k not in stalled), key=rank)
    current, path = start, []
    while current[1]:
        current, edges = choices[current]
        path.append(edges)
    return dict(worst=rank(start), prefix=trace(graph["parents"], start), rounds=path,
                histogram={str(i): n for i, n in sorted(histogram.items())},
                resolved={str(i): n for i, n in sorted(released.items())},
                stalled=dict(Counter(PHASES[p] for _, p in stalled)))
