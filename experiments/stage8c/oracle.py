"""Unbounded transfer ordinals observed two receiving edges later.

No ring, Gray pointers or toggle equations are shared with the implementation.
Every event is computed before a DUT is run.
"""
from collections import Counter, deque

from . import TRAFFIC


class Crossing:
    def __init__(self, design):
        self.design = design
        self.totals = Counter()
        self.lines = dict.fromkeys(design.inputs, 0) | {"clk_dst": 1}
        self.reset()

    def reset(self):
        self.queued = deque()
        self.pushed = self.popped = self.src_edges = self.dst_edges = 0
        # Each observation stores the peer's unbounded cumulative count at
        # that sampling instant. None means that peer was still in reset.
        self.read_samples = deque([None, None], maxlen=2)
        self.write_samples = deque([None, None], maxlen=2)
        self.offered, self.prior, self.recent, self.total, self.previous = 1, 0, 0, 0, 0

    def outputs(self):
        pins = {}
        depth = self.design.depth
        if depth:
            read, written = self.read_samples[0], self.write_samples[0]
            ready = read is not None and self.pushed - read < depth
            valid = written is not None and written > self.popped
            pins.update(ready_in=int(ready), valid_out=int(valid))
            if depth > 1:
                pins.update(data_out=self.queued[0] if valid else 0)
        if self.design.top in ("Twins", "Relay"):
            pins.update(offered=self.offered, prior=self.prior, recent=self.recent,
                        total=self.total, previous=self.previous)
        return pins

    def step(self, **changes):
        pins = self.lines | changes
        src = pins["clk_src"] and not self.lines["clk_src"]
        dst = not pins["clk_dst"] and self.lines["clk_dst"]
        self.lines = pins
        old = self.outputs()
        if not pins["rst_n"]:
            self.totals["cancelled"] += len(self.queued)
            self.totals["reset_with_edges"] += int(src or dst)
            self.reset()
            return pins, self.outputs()

        tx = src and self.src_edges >= 2
        rx = dst and self.dst_edges >= 2
        put = tx and pins["valid_in"] and old.get("ready_in", 1)
        get = rx and pins["ready_out"] and old.get("valid_out", 1)
        # Snapshot both domains before either transfer. Even a peer release
        # occurring now cannot be seen at this same sampling instant.
        if tx:
            self.prior = self.offered
            self.read_samples.append(self.popped if self.dst_edges >= 2 else None)
        if rx:
            self.previous = self.total
            self.write_samples.append(self.pushed if self.src_edges >= 2 else None)
        self.src_edges += int(src)
        self.dst_edges += int(dst)
        self.totals["simultaneous"] += int(src and dst)
        if self.design.depth:
            self.totals["blocked_input"] += int(tx and pins["valid_in"] and not put)
            self.totals["blocked_output"] += int(rx and old["valid_out"] and not pins["ready_out"])
            self.totals["both_transfers"] += int(put and get)
            if put and len(self.queued) >= self.design.depth:
                raise ValueError("overflow before a simultaneous pop")
            if get:
                value = self.queued.popleft()
                self.popped += 1
                self.totals["delivered"] += 1
            if put:
                self.queued.append(pins.get("data_in", self.offered))
                self.pushed += 1
                self.totals["accepted"] += 1
        elif get:
            value = pins["data_in"]
        if put:
            self.offered = (self.offered+1) % 256
        if get:
            self.recent, self.total = value, (self.total+value) % 256

        new = self.outputs()
        if not src and new.get("ready_in") != old.get("ready_in"):
            raise ValueError("a stopped producer changed readiness")
        if not dst and new.get("valid_out") != old.get("valid_out"):
            raise ValueError("a stopped consumer changed validity")
        return pins, new


class Calendar:
    def __init__(self, design):
        self.oracle = Crossing(design)
        self.events = []
        self.streams = []
        self.epoch = 0

    def add(self, **pins):
        self.events.append(self.oracle.step(**pins))

    def restart(self, simultaneous=False):
        # Also assert in the middle of a stalled transfer, with the clocks
        # stopped. Deassert on the inactive edges if they were just pulsed.
        self.epoch += 1
        self.add(rst_n=0, clk_src=int(simultaneous), clk_dst=int(not simultaneous))
        self.add(rst_n=1, clk_src=0, clk_dst=1, valid_in=0, ready_out=0)

    def tick(self, src, dst, valid=0, ready=0, value=None):
        d = self.oracle.design
        pins = dict(valid_in=int(valid), ready_out=int(ready))
        if "data_in" in d.inputs:
            ordinal = self.oracle.pushed
            if value is None:
                value = ((ordinal+1)*0x9E3779B9) ^ (ordinal >> 3) ^ self.epoch
            pins["data_in"] = value % (1 << d.width)
        # First expose the exact pre-edge vector, then change both clocks as
        # one atomic assignment. The return edge must not clock either bank.
        self.add(**pins)
        if src or dst:
            self.add(clk_src=int(src), clk_dst=int(not dst))
            self.add(clk_src=0, clk_dst=1)

    def repeat(self, count, *args):
        for _ in range(count):
            self.tick(*args)

    def twins(self):
        self.restart()
        self.tick(1, 1, 1, 1, 255)
        self.restart()
        for n in range(6):
            self.tick(1, 0, 1, 1, n+1)
        for n in range(5):
            self.tick(0, 1, 1, 1, n+10)
        self.restart(simultaneous=True)
        for n in range(18):
            self.tick(1, 1, n % 3 != 0, n % 4 != 0, 233+n)
        self.restart()
        for n in range(32):
            self.tick(n % 2 == 0, n % 3 == 0, 1, 1, 13*n)

    def directed(self):
        o = self.oracle
        d = o.design.depth
        self.restart()
        self.tick(1, 1, 1, 1)
        self.restart()
        self.repeat(8, 1, 0, 1, 0)
        if o.pushed:
            raise ValueError("source opened before destination release")
        self.restart()
        self.repeat(4, 1, 1)
        self.repeat(d, 1, 0, 1)
        self.tick(0, 1)
        if o.outputs()["valid_out"]:
            raise ValueError("a single destination edge exposed data")
        self.tick(0, 1)
        if not o.outputs()["valid_out"]:
            raise ValueError("missing two-edge notification")
        self.tick(0, 1, 0, 1)
        self.tick(1, 0)
        if o.outputs()["ready_in"]:
            raise ValueError("a single source edge returned credit")
        self.tick(1, 0)
        if not o.outputs()["ready_in"]:
            raise ValueError("missing two-edge credit")
        self.restart()
        self.repeat(4, 1, 1)
        self.repeat(d, 1, 0, 1)
        self.repeat(2, 0, 1)
        self.repeat(32, 1, 1, 1, 0)
        if o.pushed != d or not o.outputs()["valid_out"]:
            raise ValueError("wrong capacity or missing blocking case")
        self.restart()  # stopped-clock flush of a full queue and visible head
        self.repeat(8, 0, 1, 0, 1)
        self.repeat(4, 1, 1)
        self.tick(1, 0, 1)
        self.restart(simultaneous=True)  # abort before the peer sees the offer
        self.repeat(4, 1, 1)
        self.repeat(d, 1, 0, 1)
        self.repeat(d+2, 0, 1, 0, 1)
        if o.popped != d or o.queued:
            raise ValueError("stopped-source drain failed")
        self.repeat(4, 1, 1, 0, 1)

    def stream(self, source, dest, phase, items):
        o = self.oracle
        start = len(self.events)+1
        goal = o.popped+items
        before = o.totals.copy()
        for t in range(50000):
            self.tick(t % source == 0, t % dest == phase, o.pushed < goal, t % 37 < 19)
            if o.popped == goal:
                break
        else:
            raise ValueError(f"timeout {source}/{dest}+{phase}, received {o.popped}, expected {goal}")
        transfers = dict(o.totals-before)
        self.repeat(24, 1, 1, 0, 1)
        if o.pushed != goal or o.popped != goal or o.queued:
            raise ValueError("incomplete delivery or spurious transfer during drain")
        self.streams.append(dict(source=source, destination=dest, phase=phase, first=start,
                                 last=len(self.events), steps=t+1, activity=transfers))


def workload(design, quick=False):
    calendar = Calendar(design)
    if design.depth:
        calendar.directed()
        for schedule in TRAFFIC:
            calendar.stream(*schedule, (2 if quick else 64)*design.depth)
    else:
        calendar.twins()
    totals = calendar.oracle.totals
    if totals["accepted"] != totals["delivered"] + totals["cancelled"]:
        raise ValueError("inconsistent accepted, delivered and cancelled totals")
    return calendar.events, dict(events=len(calendar.events), totals=dict(totals), streams=calendar.streams)
