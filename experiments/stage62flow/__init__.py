"""Independent frame-tag oracle, represented as delivery dates in enabled cycles."""
from collections import Counter, deque
from random import Random


def events(depth):
    rng = Random(1762)
    inflight = deque()
    counters = Counter()
    rows = []
    frame = advances = 0
    hold = None

    def pins(consume):
        active = bool(inflight and inflight[0][0] == advances)
        return f"{int(not active or consume)}{int(active)}{inflight[0][1] if active else 0:05b}"

    def cycle(clk, rst, valid, last, consume):
        data = dict(clk=clk, rst=rst, valid_in=valid, last=last, consume=consume)
        rows.append((data, pins(consume) if rows else "xxxxxxx"))

    for i in range(400):
        if i <= 12:
            rst = int(i in (0, 10))
            valid, last, consume = int(i != 0), int(i % 2 == 0), int(i in range(1, 6))
        elif i >= 394:
            rst, valid, last, consume = 0, 0, 0, 1
        else:
            rst, valid, last, consume = int(i in (65, 188)), int(rng.random() < .8), rng.randrange(2), rng.randrange(2)
        if hold is not None:
            valid, last = hold
        hold = None
        cycle(0, rst, valid, last, consume)
        if rst:
            counters["cancelled"] += len(inflight)
            counters["reset_stalled"] += int(pins(consume)[0] == "0")
            inflight.clear()
            advances = frame = 0
        elif pins(consume)[0] == "1":
            if pins(consume)[1] == "1":
                inflight.popleft()
                counters["delivered"] += 1
            if valid:
                counters["accepted"] += 1
                inflight.append((advances + depth, frame + last * 16))
                frame += last
                if frame == 16:
                    counters["wraps"] += 1
                    frame = 0
            else:
                counters["bubbles"] += 1
            advances += 1
        else:
            counters["blocked"] += 1
            hold = (valid, last)
        cycle(1, rst, valid, last, consume)
        # A high-level pulse is withdrawn before the next clock edge.
        cycle(1, 1-rst, 1-valid, 1-last, 1-consume)
        cycle(0, rst, valid, last, consume)
    if inflight or counters["delivered"] + counters["cancelled"] != counters["accepted"]:
        raise ValueError("incomplete drain")
    return rows, dict(counters)
