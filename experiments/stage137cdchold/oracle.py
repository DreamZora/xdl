"""Counts and FIFO queues, not binary pointers, Gray encoding or RTL."""
from collections import Counter, deque
from random import Random


class Route:
    def __init__(self, depth):
        self.depth = depth
        self.rows = deque()
        self.put = self.taken = 0
        self.producer = deque([None] * 2, maxlen=2)
        self.consumer = deque([None] * 2, maxlen=2)

    def ready(self):
        count = self.producer[0]
        return count is not None and self.put - count < self.depth

    def visible(self):
        count = self.consumer[0]
        return count is not None and count > self.taken

    def advance(self, tx, rx, released, offer, take):
        write = tx and self.ready() and offer is not None
        read = rx and self.visible() and take
        a, b = released
        if tx and a:
            self.producer.append(self.taken if b else None)
        if rx and b:
            self.consumer.append(self.put if a else None)
        if read:
            self.taken += 1
            self.rows.popleft()
        if write:
            self.put += 1
            self.rows.append(offer)
        if len(self.rows) > self.depth:
            raise ValueError("overflow")


def schedule(edited):
    count = 1249 if edited else 1600
    for i in range(count):
        draining = i >= count - 104
        reset = i in ((0, 131, 225, 658, 946) if edited else (0, 179, 203, 452, 887, 1260))
        home = (i < 64 or i % 4 != 1) and not 164 <= i < 206
        remote = (i < 64 or i % 5 != 2) and not (98 <= i < 145 or 430 <= i < 475)
        pause = i % 17 in (5, 8, 9, 10)
        take = i > 29 and i % 11 < 6 and not 614 <= i < 676
        yield (home or draining, remote or draining, reset, int(pause and not draining),
               int(take or draining), not draining)


def ports(edited):
    if edited:
        return (dict(home=1, remote=1, rst_n=1, offer=1, load=6, lane=3, bad=1, last=1, take=1),
                dict(ready=1, valid=1, value=6, origin=3, fault=1, tail=1))
    return (dict(home=1, remote=1, rst_n=1, offer=1, code=4, rack=4, audit=1,
                 rush=1, take=1, pause=1),
            dict(ready=1, issued=1, stamp=1, valid=1, result=4, source_id=4, audited=1, urgent=1))


def vectors(depth, edited=False):
    rng = Random(13724 if edited else 13723)
    inputs, outputs = ports(edited)
    fields = list(inputs)[4:8]
    stats = Counter()
    rows = []
    for i, (home, remote, reset, pause, take, inject) in enumerate(schedule(edited)):
        if reset:
            if i:
                stats["cancelled"] += len(expected)
                stats["reset_busy"] += bool(expected)
            expected = deque()
            request, reply = Route(depth), Route(depth)
            ages = [0, 0]
            offer = None
        if inject and offer is None and not reset and (i < 64 or rng.randrange(5)):
            offer = tuple(rng.getrandbits(inputs[name]) for name in fields)
        pins = dict(home=0, remote=1, rst_n=int(not reset), offer=int(offer is not None),
                    take=take, **dict(zip(fields, offer or (0, 0, 0, 0))))
        if not edited:
            pins["pause"] = pause

        def sample():
            dest = request if edited else reply
            valid = dest.visible()
            data = dest.rows[0] if valid else (0, 0, 0, 0)
            result = dict(ready=int(request.ready()), valid=int(valid),
                          **dict(zip(list(outputs)[-4:], data)))
            if not edited:
                result["issued"] = int(request.visible() and reply.ready() and not pause)
                result["stamp"] = request.rows[0][2] if request.visible() else 0
            return result

        pre = sample()
        rows.append((pins, pre))
        if not reset:
            stats["both"] += home and remote
            stats["home_stopped"] += not home
            stats["remote_stopped"] += not remote
            stats["blocked"] += bool(pre["valid"] and not take)
            stats["full"] += bool(offer and not pre["ready"] and len(request.rows) == depth)
            if (remote if edited else home) and pre["valid"] and take:
                if tuple(pre[key] for key in list(outputs)[-4:]) != expected.popleft():
                    raise ValueError("misordered transfer")
                stats["delivered"] += 1
            if remote and pre.get("issued"):
                stats["replied"] += 1
            push = offer is not None and home and pre["ready"]
            up = [age >= 2 for age in ages]
            if not edited:
                answer = request.rows[0] if pre["issued"] else None
                reply.advance(remote, home, up[::-1], answer, take)
            request.advance(home, remote, up, offer, take if edited else pre["issued"])
            if push:
                stats["accepted"] += 1
                expected.append(offer)
                offer = None
            ages[0] += home
            ages[1] += remote
        rows.append((dict(pins, home=int(home), remote=int(not remote)), sample()))
    if (expected or offer is not None or stats["accepted"] != stats["delivered"] + stats["cancelled"]
            or not all(stats[k] for k in ("both", "full", "blocked", "reset_busy", "delivered",
                                           "home_stopped", "remote_stopped"))):
        raise ValueError(stats)
    return rows, dict(stats)
