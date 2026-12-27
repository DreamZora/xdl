"""Pin-level reference. Queue entries are tuples and each field is an optional byte."""
from collections import Counter, deque
from random import Random

from . import INPUTS


class Reference:
    def __init__(self):
        self.prev = dict.fromkeys(INPUTS, 0)
        self.stats = Counter()
        self.reset()

    def reset(self):
        self.samples = deque()
        # Observe unbounded totals after two receiving edges. None marks an unreleased peer.
        self.receipts = deque([None, None], maxlen=2)
        self.departures = deque([None, None], maxlen=2)
        self.in_count = self.out_count = self.source = self.host = 0
        self.slots = [[None, None] for _ in range(8)]
        self.last = self.reply = (0, 0, 0)
        self.applied = self.pending = False

    def ready(self, take):
        data = self.departures[0] is not None and self.in_count-self.departures[0] < 4
        query = self.host >= 3 and (not self.pending or take)
        return int(data), int(query)

    def view(self, slot):
        lo, hi = self.slots[slot]
        flags = int(lo is not None) + 2*int(hi is not None)
        return slot, flags, (lo or 0) + 256*(hi or 0)

    def output(self, take):
        ready, room = self.ready(take)
        i, mask, word = self.last
        j, flags, visible = self.reply
        return dict(sample_ready=ready, applied=int(self.applied), updated_slot=i, updated_lanes=mask,
                    updated_value=word, query_ready=room, reply_valid=int(self.pending),
                    reply_slot=j, reply_lanes=flags, reply_value=visible)

    def step(self, p):
        src = p["sensor_clk"] and not self.prev["sensor_clk"]
        dst = p["host_clk"] and not self.prev["host_clk"]
        active = self.prev["rst_n"]
        self.prev = p
        ready, room = self.ready(p["take"])
        available = self.receipts[0] is not None and self.out_count < self.receipts[0]
        commit = dst and available and p["enable"]
        ask = dst and room and p["query"]
        st = self.stats
        if not p["rst_n"]:
            if active:
                st["discarded"] += len(self.samples)
                st["reply_cancelled"] += int(self.pending)
                st["reset_on_update"] += int(commit)
                st["reset_stopped"] += int(not (src or dst))
                st["reset_full"] += int(len(self.samples) == 4)
                st["reset_during_release"] += int(min(self.source, self.host) < 2)
            self.reset()
            return self.output(p["take"])

        # Sample the peer before either side can change its local total.
        if src and self.source >= 2:
            self.departures.append(self.out_count if self.host >= 2 else None)
        if dst and self.host >= 2:
            self.receipts.append(self.in_count if self.source >= 2 else None)
        self.source += int(src)
        self.host += int(dst)
        st["both_rising"] += int(src and dst)
        if dst:
            if self.pending and p["take"]:
                st["replies"] += 1
                st["replaced"] += int(ask)
                self.pending = False
            if ask:
                self.reply = self.view(p["query_slot"])
                self.pending = True
                st["queries"] += 1
                st["invalid_fields"] += 2-self.reply[1].bit_count()
            elif self.pending:
                st["held"] += 1
            self.applied = bool(commit)
            self.last = (0, 0, 0)
            if commit:
                self.last = slot, lanes, value = self.samples.popleft()
                self.out_count += 1
                st["applied"] += 1
                st[f"mask_{lanes}"] += 1
                st[f"slot_{slot}"] += 1
                if self.pending and self.reply[0] == slot and lanes:
                    st["same_slot" if ask else "held_during_update"] += 1
                for field, byte in enumerate(value.to_bytes(2, "little")):
                    if lanes & (1 << field):
                        self.slots[slot][field] = byte
            elif available:
                st["disabled"] += 1
        if src and p["sample_valid"]:
            if ready:
                self.samples.append((p["slot"], p["lanes"], p["reading"]))
                self.in_count += 1
                st["accepted"] += 1
                st["simultaneous_io"] += int(commit)
            else:
                st["blocked"] += 1
        if len(self.samples) > 4:
            raise ValueError("reference FIFO overflow")
        return self.output(p["take"])


class Schedule:
    def __init__(self):
        self.model = Reference()
        self.events = []
        self.event()

    def event(self, **changes):
        pins = self.model.prev | changes
        self.events.append(dict(inputs=pins, expect=self.model.step(pins)))

    def tick(self, src=1, dst=1, *, sample=None, read=None, enable=1, take=1, reset=False):
        slot, lanes, reading = sample or (0, 0, 0)
        self.event(sensor_clk=0, host_clk=0, rst_n=1, sample_valid=int(sample is not None),
                   slot=slot, lanes=lanes, reading=reading, query=int(read is not None),
                   query_slot=read or 0, enable=enable, take=take)
        self.event(sensor_clk=src, host_clk=dst, rst_n=int(not reset))

    def warm(self):
        for _ in range(5):
            self.tick()

    def drain(self):
        for _ in range(10):
            self.tick()
        for slot in range(8):
            self.tick(read=slot)
        self.tick()


def directed():
    t = Schedule()
    t.warm()
    for mask, value in [(3, 0xa55a), (1, 0xee44), (2, 0x7766), (0, 0x1122)]:
        t.tick(sample=(3, mask, value), enable=0)
    for _ in range(5):
        t.tick(read=3)
    # Keep the last query blocked while the same slot is updated again.
    t.tick(sample=(3, 3, 0xc0de), read=3, take=0)
    for _ in range(5):
        t.tick(read=3, take=0)
    t.tick(read=3)
    t.tick(read=3)
    t.drain()
    return t.events


def interrupt():
    t = Schedule()
    t.tick(dst=0)
    t.event(sensor_clk=0, rst_n=0)
    for _ in range(7):
        t.tick(src=0, read=7)
    t.warm()
    t.tick(sample=(7, 3, 0xbeef))
    for _ in range(5):
        t.tick(src=0, read=7)
    # Fill all four places with host clock halted, then hold one more offer.
    for _ in range(3):
        t.tick(dst=0, take=0)
    for i in range(4):
        t.tick(dst=0, sample=(i, 3, 0xf000+i), take=0)
    for _ in range(9):
        t.tick(dst=0, sample=(7, 3, 0xbabe), take=0)
    t.event(sensor_clk=0, rst_n=0)
    # Stagger release in the other direction. Only the low byte is valid now.
    for _ in range(8):
        t.tick(dst=0)
    t.warm()
    t.tick(sample=(7, 1, 0x5533), read=7)
    for _ in range(5):
        t.tick(src=0, read=7)
    t.tick(sample=(7, 2, 0xff00), read=7, enable=0)
    for _ in range(3):
        t.tick(src=0, enable=0, take=0)
    t.tick(read=7, reset=True)
    t.warm()
    t.drain()
    return t.events


def stream(seed, src_period, host_period, phase):
    t = Schedule()
    rng = Random(seed)
    sample = read = None
    for n in range(720):
        src = int(n % src_period == 0 and not 400 <= n < 452)
        dst = int(n % host_period == phase and not 124 <= n < 178)
        if sample is None and rng.randrange(5):
            sample = (rng.randrange(8), rng.randrange(4), rng.randrange(65536))
        if read is None and rng.randrange(5):
            read = rng.randrange(8)
        take = int(rng.randrange(4) != 0)
        ready, room = t.model.ready(take)
        reset = n in (261, 523)
        t.tick(src, dst, sample=sample, read=read, enable=int(rng.randrange(4) != 0),
               take=take, reset=reset)
        if reset or (src and ready):
            sample = None
        if reset or (dst and room):
            read = None
    for _ in range(8):
        ready, room = t.model.ready(1)
        t.tick(sample=sample, read=read)
        if ready:
            sample = None
        if room:
            read = None
    if sample is not None or read is not None:
        raise ValueError("source still blocked")
    t.drain()
    return t.events


def sweep():
    """Cross every slot, prior occupancy of its two fields, and incoming mask."""
    t = Schedule()
    for slot in range(8):
        for prior in range(4):
            for mask in range(4):
                t.event(sensor_clk=0, host_clk=0, rst_n=0)
                t.warm()
                t.tick(sample=(slot, prior, 0x12b0+slot))
                t.tick(sample=(slot, mask, 0xc84f-slot))
                t.tick()
                for _ in range(3):
                    t.tick(read=slot)
                t.tick()
    return t.events


def cases():
    return dict(directed=directed(), interrupt=interrupt(), fast_sensor=stream(3101, 2, 5, 1),
                fast_host=stream(3102, 5, 2, 0), skew=stream(3103, 5, 7, 4), sweep=sweep())
