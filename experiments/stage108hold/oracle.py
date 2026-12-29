"""Two sinks consume independent copies. Never consult DUT state to schedule arrivals."""

from random import Random

from experiments.stage78lang import require, word


WIDTHS = {"calibrate": (1, 7, 17), "dispatch": (1, 5, 11)}
FAULTS = ("swap_ack", "stale_revision", "lose_replacement")


def ports(top, w):
    if top == "calibrate":
        return (dict(clk=1, rst=1, active=1, offered=1, gain=w, revision=3, take=2),
                dict(room=1, visible=2, meter=w+3, audit=w+3))
    return (dict(clk=1, rst=1, active=1, offered=1, token=w, enabled=2, take=2),
            dict(room=1, visible=2, first=w, second=w))


def sequence(rng):
    # rst, attempt, enabled, take
    yield 1, 1, 3, 3
    for sink in (1, 2):
        yield 0, 1, 0, 3
        yield 0, 1, sink, 3
        yield 0, 1, sink, 3
        yield 1, 1, 3, 3
    for i in range(6):
        yield 0, 1, 3, 3
    for i in range(9):
        yield 0, 1, i % 4, 1
    for i in range(300):
        yield int(i in (53, 54, 137, 246)), rng.randrange(2), rng.randrange(4), rng.randrange(4)
    for _ in range(4):
        yield 0, 0, 3, 3


def trace(top, w):
    _, outputs = ports(top, w)
    rng = Random(8200 + w)
    stations = [[], []]
    rows = []
    sent = 0
    pending = None
    delivered, cancelled = [0, 0], [0, 0]
    replaced = suspended = 0

    def observe():
        front = [sub[0] if sub and not rst and enabled >> i & 1 else None
                 for i, sub in enumerate(stations)]
        used = sum((x is not None) << i for i, x in enumerate(front))
        free = not rst and all(not sub or ((used & take) >> i & 1)
                               for i, sub in enumerate(stations))
        values = dict(room=int(free), visible=used)
        if top == "calibrate":
            meter, audit = [x if x else (0, 0) for x in front]
            values.update(meter=(meter[1] << w) + meter[0], audit=(audit[0] << 3) + audit[1])
        else:
            values.update(first=front[0][0] if front[0] else 0,
                          second=front[1][0] if front[1] else 0)
        return values

    def sample(level, outputs_now):
        rows.append((dict(inputs, clk=level), {k: word(outputs_now[k], n) for k, n in outputs.items()}))

    for rst, issue, enabled, take in sequence(rng):
        raw = (rng.getrandbits(w), rng.getrandbits(3))
        if pending is None and issue:
            pending = raw
        value, revision = pending or raw
        inputs = dict(rst=rst, active=1-rst, offered=int(pending is not None), take=take)
        if top == "calibrate":
            inputs.update(gain=value, revision=revision)
            enabled = 3
        else:
            inputs.update(token=value, enabled=enabled)
        before = observe()
        sample(0, before)
        if rst:
            pending = None
            for i, sub in enumerate(stations):
                cancelled[i] += len(sub)
                sub.clear()
        else:
            for i, sub in enumerate(stations):
                if (before["visible"] & take) >> i & 1:
                    sub.pop()
                    delivered[i] += 1
                elif sub and (take >> i & 1) and not (enabled >> i & 1):
                    suspended += 1
            if pending is not None and before["room"]:
                replaced += bool(before["visible"] & take)
                for sub in stations:
                    sub.append(pending)
                sent += 1
                pending = None
        for i, sub in enumerate(stations):
            require(sent == delivered[i] + cancelled[i] + len(sub) and len(sub) <= 1, "conservation")
        sample(1, observe())

    require(not any(stations) and pending is None, "not drained")
    require(min(cancelled) and replaced and (top == "calibrate" or suspended), "uncovered")
    return rows, dict(cycles=len(rows)//2, accepted=sent, delivered=delivered, cancelled=cancelled,
                      replacements=replaced, suspended=suspended)
