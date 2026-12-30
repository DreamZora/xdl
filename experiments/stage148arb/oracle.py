"""Model offers by service order and one independent receipt queue per lane."""
from collections import Counter, deque
from random import Random

from experiments.rtl_map.audit import require


def pack(items, bits):
    return sum((value or 0) << (bits * i) for i, value in enumerate(items))


class Service:
    def __init__(self, n, counts):
        self.counts = counts
        self.offers = [None] * n
        self.order = deque(range(n))
        self.lock = None
        self.skipped = [0] * n

    def select(self):
        if self.lock is not None:
            return self.lock
        return next((i for i in self.order if self.offers[i] is not None), None)

    def transfer(self, accepted):
        winner = self.select()
        if winner is None:
            return
        self.counts["locked"] += int(self.lock is not None)
        if not accepted:
            self.lock = winner
            return
        require(accepted == 1 << winner, "acknowledged a different source")
        self.counts["merges"] += 1
        self.lock = None
        self.skipped[winner] = 0
        for i, word in enumerate(self.offers):
            if i != winner and word is not None:
                self.skipped[i] += 1
                self.counts["skipped_max"] = max(self.counts["skipped_max"], self.skipped[i])
                require(self.skipped[i] < len(self.offers), "starved a pending offer")
        self.order.rotate(-self.order.index(winner) - 1)


class Group:
    def __init__(self, n, counts):
        self.counts = counts
        self.queues = [deque() for _ in range(n)]

    def observe(self, consume, bits):
        full = all(self.queues)
        ready = sum(1 << i for i, q in enumerate(self.queues) if not q or full and consume)
        payload = pack((q[0] for q in self.queues), bits) if full else 0
        return ready, int(full), payload

    def transfer(self, consume, arrivals):
        pop = consume and all(self.queues)
        self.counts["bundles"] += int(pop)
        for q, word in zip(self.queues, arrivals, strict=True):
            if pop:
                q.popleft()
            if word is not None and not q:
                q.append(word)
                self.counts["accepted_items"] += 1
                self.counts["refilled"] += int(pop)

    def cancel(self):
        self.counts["cancelled"] += sum(len(q) for q in self.queues)


def workload(top, n, w):
    audio = top == "audio"
    require(audio or top == "dispatch", top)
    k = max(1, (n - 1).bit_length())
    bits = w if audio else k + w
    if audio:
        inputs = dict(clk=1, rst=1, channel_id=k, valid=1, sample=w, take=1,
                      alarms=n, levels=n * w, read_alarm=1)
        outputs = dict(ready=1, miss=1, present=1, frame=n * w, ack=n,
                       winner=n, alarm=1, level=w)
    else:
        inputs = dict(clk=1, rst=1, requests=n, jobs=n * bits, room=n,
                      acks=n, receipts=n * bits, audit=1)
        outputs = dict(accepted=n, grant=n, offers=n, commands=n * bits, miss=1,
                       can_ack=n, complete=1, bundle=n * bits)

    counts = Counter(skipped_max=0)
    rng = Random(148)
    all_lanes = (1 << n) - 1
    rows = []
    service, group = Service(n, counts), Group(n, counts)
    pending = [None] * n
    channels = deque()
    sender = None

    def observe():
        i = service.select()
        selected = 0 if i is None else 1 << i
        value = 0 if i is None else service.offers[i]
        room, complete, payload = group.observe(consume, bits)
        if audio:
            return dict(ready=int(valid and bool(room & (1 << channel))),
                        miss=int(valid and channel >= n), present=complete, frame=payload,
                        ack=selected if out else 0, winner=selected, alarm=int(i is not None),
                        level=value)
        destination = value >> w
        targets = 1 << destination if selected and destination < n else 0
        return dict(accepted=selected if targets & out else 0, grant=selected, offers=targets,
                    commands=(value << (destination * bits)) if targets else 0,
                    miss=int(destination >= n), can_ack=room, complete=complete, bundle=payload)

    # A stalled last lane sees earlier arrivals; then every source competes.
    # Cancel loaded slots, force an invalid address where representable, recover.
    for t in range(240 + 5 * n + 4):
        rst = int(t in (0, 38, 41, 131))
        draining = t >= 240
        invalid = t == 39 and n < 1 << k
        blocked = t in (1, 2, 36, 37, 40)
        randomize = 42 <= t < 240
        out = 1 if audio else all_lanes
        if blocked:
            out = 0
        elif randomize:
            out = rng.getrandbits(1 if audio else n)
        consume = 0 if 31 <= t <= 38 else rng.getrandbits(1) if randomize else 1
        for i in range(n):
            if rst or draining or service.offers[i] is not None:
                continue
            if (t == 1 and i != n - 1) or (randomize and rng.randrange(4) != 0):
                continue
            value = rng.getrandbits(w)
            if not audio:
                value |= (n if invalid else rng.randrange(n)) << w
            service.offers[i] = value
        requests = sum(1 << i for i, word in enumerate(service.offers) if word is not None)
        data = pack(service.offers, bits)
        if audio:
            # One occurrence of every channel per frame, in arbitrary order.
            if not channels and sender is None and not draining and not rst:
                channels.extend(rng.sample(range(n), n))
            if sender is None and channels and (not randomize or rng.randrange(4)):
                sender = (n if invalid else channels.popleft(), rng.getrandbits(w))
            valid = int(sender is not None)
            channel, sample = sender or (0, 0)
            pins = dict(rst=rst, channel_id=channel, valid=valid, sample=sample, take=consume,
                        alarms=requests, levels=data, read_alarm=out)
        else:
            # Drain to the same receipt count on every input, including pending offers.
            backlog = [len(q) + int(v is not None) for q, v in zip(group.queues, pending)]
            for i in range(n):
                if rst or pending[i] is not None:
                    continue
                if draining and backlog[i] == max(backlog):
                    continue
                if randomize and rng.randrange(3) == 0:
                    continue
                pending[i] = rng.getrandbits(bits)
            acks = sum(1 << i for i, v in enumerate(pending) if v is not None)
            pins = dict(rst=rst, requests=requests, jobs=data, room=out, acks=acks,
                        receipts=pack(pending, bits), audit=consume)
        before = observe()
        row = dict(inputs=pins)
        if rows:
            row["before"] = before
        accepted = before["ack" if audio else "accepted"]
        counts["misroutes"] += before["miss"] if not rst else 0
        if rst:
            group.cancel()
            service.order = deque(range(n))
            service.lock = None
            service.skipped = [0] * n
            group = Group(n, counts)
        else:
            service.transfer(accepted)
            if audio:
                arrivals = [sample if before["ready"] and i == channel else None for i in range(n)]
            else:
                arrivals = pending[:]
            group.transfer(consume, arrivals)
        # Inputs remain driven until the post-edge observation is complete.
        row["expect"] = observe()
        rows.append(row)
        if rst:
            service.offers = [None] * n
            pending = [None] * n
            channels.clear()
            sender = None
        else:
            if accepted:
                service.offers[accepted.bit_length() - 1] = None
            if audio and before["ready"]:
                sender = None
            elif not audio:
                for i in range(n):
                    if before["can_ack"] & (1 << i):
                        pending[i] = None
        if draining and not any(group.queues) and not channels and sender is None and all(
                x is None for x in pending + service.offers):
            break
    else:
        raise ValueError("did not drain")
    require(counts["accepted_items"] == counts["bundles"] * n + counts["cancelled"], counts)
    require(counts["locked"] and counts["cancelled"] and counts["refilled"], counts)
    require(counts["skipped_max"] == n - 1, counts)
    require(bool(counts["misroutes"]) == (n < 1 << k), counts)
    return inputs, outputs, rows, dict(counts)
