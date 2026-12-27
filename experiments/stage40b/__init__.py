"""An always-running selector inside a four-credit cancellable dispatcher."""
from pathlib import Path
from random import Random

from ..stage30c import oracle, vectors

HERE = Path(__file__).resolve().parent
PINS = ("rst", "cancel", "offer", "req", "tag_in", "ready_out")
OUTPUTS = ("ready_in", "present", "tag_out", "grant", "nonempty", "multiple", "inflight", "buffered")
EMPTY = dict.fromkeys(OUTPUTS, 0)
BURST = tuple(vectors(65))


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def schedule():
    """Keep identical pins for both latencies. Hold each blocked offer until transfer or flush."""
    rows, pending = [], {2: [], 3: []}
    tag, held = 0, None

    def send(group, value=None, ready=1, cancel=0, rst=0, reuse=None):
        nonlocal held, tag
        t = len(rows)
        stop = cancel or rst
        # Producer issues only if both implementations can accept, or both are blocked.
        # This controls traffic only. Expected outputs are derived separately below.
        for lag, deadlines in pending.items():
            if stop:
                deadlines.clear()
            elif ready and deadlines and deadlines[0] <= t:
                deadlines.pop(0)
        room = {len(deadlines) < 4 for deadlines in pending.values()}
        if held is None and value is not None and len(room) == 1:
            tag += 1
            held = (tag if reuse is None else reuse, value)
        current = held if held is not None else (0xffff, (1 << 65)-1)
        rows.append((group, dict(rst=rst, cancel=cancel, offer=int(held is not None),
                                 req=current[1], tag_in=current[0], ready_out=ready)))
        if stop:
            held = None
        elif held is not None:
            require(len(room) == 1, "blocked producers split")
            if True in room:
                for lag, deadlines in pending.items():
                    deadlines.append(t+lag+1)
                held = None

    def drain():
        for _ in range(10):
            send("drain")
        require(not any(pending.values()) and held is None, "source did not drain")

    send("boot", 1, rst=1)
    for word in BURST:
        send("continuous", word)
    drain()
    for i in range(12):
        send("blocked", 1 << (64-i), ready=0)
    for i in range(12):
        send("recover", i)
    drain()
    # Kill a partially full pipeline before its first response. Reuse its tag.
    send("early", 3)
    old = tag
    send("early", 0, cancel=1)
    send("reuse", 1 << 64, reuse=old)
    drain()
    for rst, cancel in ((0, 1), (1, 0), (1, 1)):
        for i in range(10):
            send("fill", i, ready=0)
        send("flush", 13, rst=rst, cancel=cancel)
        send("flush", 14, rst=rst, cancel=cancel)
        send("restart", 19)
        drain()
    rng = Random(4002)
    for _ in range(2048):
        send("random", rng.getrandbits(65) if rng.randrange(4) else None, rng.getrandbits(1),
             cancel=int(rng.randrange(31) == 0), rst=int(rng.randrange(103) == 0))
    drain()
    return rows


def reference(rows, lag):
    """Only accepted transactions are stored. Age determines visibility and queue residence."""
    pending, expected, delivered, visibility = [], [], [], []
    stats = dict(accepted=0, cancelled=0, reset=0, retired=0, full_exchange=0,
                 blocked_input=0, stalled_output=0, cancelled_while_ready=0,
                 reset_while_ready=0, zero_delivered=0, high_delivered=0)
    burst_start, burst_end = [], []
    seen = set()

    def observe(now):
        if pins["rst"] or pins["cancel"]:
            return EMPTY.copy()
        shown = bool(pending) and now >= pending[0][0]+lag
        ready = len(pending) < 4 or (shown and pins["ready_out"])
        saved = sum(now > start+lag for start, *_ in pending)
        view = dict(EMPTY, ready_in=int(ready), inflight=len(pending), buffered=saved)
        if shown:
            _, tag, req, _ = pending[0]
            hit, nonempty, multiple = oracle(req, 65)
            view.update(present=1, tag_out=tag, grant=hit, nonempty=nonempty, multiple=multiple)
        return view

    holding = None
    for edge, (group, pins) in enumerate(rows, 1):
        if holding:
            require(pins["offer"] and holding == (pins["tag_in"], pins["req"]), "unstable source")
        before = observe(edge-1)
        expected.append(before)
        holding = None
        if pins["rst"] or pins["cancel"]:
            kind = "reset" if pins["rst"] else "cancelled"
            stats[kind] += len(pending)
            if pending and edge-1 >= pending[0][0]+lag and pins["ready_out"]:
                stats[kind+"_while_ready"] += 1
            pending.clear()
        else:
            take = before["present"] and pins["ready_out"]
            enter = before["ready_in"] and pins["offer"]
            if enter and take and len(pending) == 4:
                stats["full_exchange"] += 1
            if take:
                start, _, req, source = pending.pop(0)
                stats["retired"] += 1
                stats["zero_delivered"] += int(req == 0)
                stats["high_delivered"] += int(req == 1 << 64)
                if source == "continuous":
                    burst_end.append(edge)
                delivered.append(edge-start)
            elif before["present"]:
                stats["stalled_output"] += 1
            if enter:
                pending.append((edge, pins["tag_in"], pins["req"], group))
                stats["accepted"] += 1
                if group == "continuous":
                    burst_start.append(edge)
            elif pins["offer"]:
                stats["blocked_input"] += 1
                holding = pins["tag_in"], pins["req"]
        after = observe(edge)
        expected.append(after)
        if after["present"] and pending[0][0] not in seen:
            seen.add(pending[0][0])
            visibility.append(edge-pending[0][0])
        require(len(pending) <= 4, "more responses than credits")
    require(not pending and not holding, "unconsumed request")
    require(stats["accepted"] == stats["retired"]+stats["cancelled"]+stats["reset"], "lost request")
    require(burst_start == list(range(2, len(BURST)+2)) and
            burst_end == [edge+lag+1 for edge in burst_start], "continuous traffic lost throughput")
    require(all(stats.values()) and max(v["buffered"] for v in expected) == 4, "missing scenario")
    stats.update(continuous=len(burst_end), first_accepted=burst_start[0], first_retired=burst_end[0],
                 min_visible=min(visibility), max_visible=max(visibility),
                 min_latency=min(delivered), max_latency=max(delivered), visible=len(visibility))
    return expected, stats
