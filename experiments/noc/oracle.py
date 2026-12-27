"""Move indivisible packets backwards from free exits, then audit only external transfers."""
from collections import Counter, defaultdict, deque
from itertools import product

from . import Fabric

EMPTY = ((None,) * 6, (1, 1))  # exits 0..2, transit, core, pair. Previous RR winners.


def pins(a=None, b=None, c=None, ready=7, reset=0):
    words = (a, b, c)
    return dict(rst=reset, offers=sum(1 << i for i, v in enumerate(words) if v is not None),
                a=a or 0, b=b or 0, c=c or 0, ready=ready)


def step(state, p):
    slots, last = state
    buf, winners = list(slots), list(last)
    for i in range(3):
        if p["ready"] & (1 << i):
            buf[i] = None
    for i in (3, 4):
        if slots[i] is not None:
            dst = slots[i] >> 10
            target = 3 if i == 4 and dst else dst
            if buf[target] is None:
                buf[target], buf[i] = slots[i], None
    sources = [p[name] if p["offers"] >> i & 1 else None for i, name in enumerate("abc")]
    taken = 0
    for dest, candidates in ((4, [buf[5], sources[2]]), (5, sources[:2])):
        if buf[dest] is not None:
            continue
        prior = last[dest - 4]
        for side in (1-prior, prior):
            if candidates[side] is None:
                continue
            buf[dest] = candidates[side]
            winners[dest - 4] = side
            if dest == 4 and side == 0:
                buf[5] = None
            else:
                taken |= 1 << (2 if dest == 4 else side)
            break
    view = dict(present=sum(1 << i for i, pkt in enumerate(slots[:3]) if pkt is not None),
                item0=slots[0] or 0, item1=slots[1] or 0, item2=slots[2] or 0, taken=taken)
    return view, EMPTY if p["rst"] else (tuple(buf), tuple(winners))


def rows():
    trace = []
    state = EMPTY

    def cycle(inputs):
        nonlocal state
        before, state = step(state, inputs)
        after, _ = step(state, inputs)
        trace.append(dict(inputs=inputs, before=before if trace else None, after=after))
        return before["taken"]

    cycle(pins(reset=1))
    cycle(pins(0x411, 0x122, 0xa33, ready=3))
    cycle(pins(0x044, 0x122, ready=3))
    cycle(pins(0x044, ready=3))
    cycle(pins(ready=3))
    cycle(pins())
    cycle(pins())
    # All exits stopped. Flush outstanding traffic before reusing sequence numbers.
    for epoch in range(2):
        sources = [deque((((s + i*2 + i//5) % 3) << 10) | (s << 8) | (i + 0x80 if not epoch else i)
                         for i in range(count)) for s, count in enumerate((80, 66, 73))]
        for n in range(512):
            if not epoch and n == 16:
                cycle(pins(reset=1))
                break
            if not any(sources) and all(x is None for x in state[0]):
                cycle(pins())
                break
            ready = 0 if n < 16 else (7 if n >= 260 else (1, 6, 2, 5, 0, 4, 3, 7, 1, 2, 4)[n % 11])
            taken = cycle(pins(*(q[0] if q else None for q in sources), ready=ready))
            for s, q in enumerate(sources):
                if taken & 1 << s:
                    q.popleft()
        else:
            raise ValueError("no bounded drain")
    return trace


def audit(trace):
    """Port-only transaction ledger, independent of router state and path length."""
    queues = defaultdict(deque)
    counts = Counter()
    seen = set()
    accepted = retired = canceled = peak = blocked = 0
    hold_in, hold_out = {}, {}
    for n, row in enumerate(trace, 1):
        pins, out = row["inputs"], row["before"]
        if pins["rst"]:
            canceled += sum(map(len, queues.values()))
            queues.clear()
            seen.clear()
            hold_in, hold_out = {}, {}
            if any(row["after"].values()):
                raise ValueError(f"{n}: reset failed")
            continue
        for i, wanted in hold_in.items():
            if not pins["offers"] & 1 << i or pins["abc"[i]] != wanted:
                raise ValueError(f"{n}: producer changed")
        for i, wanted in hold_out.items():
            if not out["present"] & 1 << i or out[f"item{i}"] != wanted:
                raise ValueError(f"{n}: stalled exit {i} moved")
        hold_in, hold_out = {}, {}
        for dst in range(3):
            if out["present"] & 1 << dst:
                pkt = out[f"item{dst}"]
                key = ((pkt >> 8) & 3, dst)
                if pkt >> 10 != dst or not queues[key] or queues[key][0] != pkt:
                    raise ValueError(f"{n}: wrong or repeated delivery {pkt:#x} at {dst}")
                if pins["ready"] & 1 << dst:
                    queues[key].popleft()
                    counts[key] += 1
                    retired += 1
                else:
                    hold_out[dst] = pkt
                    blocked += 1
        for src, name in enumerate("abc"):
            pkt = pins[name]
            if out["taken"] & 1 << src:
                if (not pins["offers"] & 1 << src or (pkt >> 8) & 3 != src
                        or pkt >> 10 > 2 or (pkt & 1023) in seen):
                    raise ValueError(f"{n}: invalid acceptance {pkt:#x}")
                seen.add(pkt & 1023)
                queues[src, pkt >> 10].append(pkt)
                accepted += 1
            elif pins["offers"] & 1 << src:
                hold_in[src] = pkt
        peak = max(peak, accepted - retired - canceled)
    if hold_in or hold_out or accepted != retired+canceled or any(queues.values()):
        raise ValueError("missing drain")
    if set(counts) != set(product(range(3), repeat=2)) or not canceled or not blocked or peak > 6:
        raise ValueError("incomplete or impossible coverage")
    return dict(samples=len(trace), accepted=accepted, delivered=retired, canceled=canceled,
                peak=peak, stalled_output_cycles=blocked,
                routes={f"{s}->{d}": value for (s, d), value in sorted(counts.items())})


def masked(trace):
    def pins(values):
        if values is not None:
            return {name: dict(value=values[name], known=(1 << w)-1) for name, w in Fabric.ports[1].items()}
    return [dict(inputs=row["inputs"], before=pins(row["before"]), after=pins(row["after"])) for row in trace]
