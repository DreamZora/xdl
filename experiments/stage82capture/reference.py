"""Specification model using absolute event times and unbounded transaction logs."""
from bisect import bisect_left
from collections import Counter

INPUTS = dict(sample_clk=1, log_clk=1, rst_n=1, offer=1, amplitude=8, take=1)
OUTPUTS = dict(space=1, next_id=4, pending=1, head_id=4, level=8, crossed=1, hits=4, total=12)
LEVELS = (160, 159, 160, 97, 161, 96, 160, 95, 255, 0, 159, 255, 160, 161, 96, 255)


def marked(history, modified, fault=None):
    """Classify the last accepted amplitude from earlier accepted values."""
    if history[-1] < (161 if fault == "threshold" else 160):
        return 0
    lower = (95 if fault == "rearm" else 96) if modified else 159
    for prior in reversed(history[:-1]):
        if prior <= lower:
            return 1
        if prior >= 160:
            return 0
    return 1


def seen(local_edges, remote_events):
    # The second most recent local edge saw only strictly earlier events.
    if len(local_edges) < 4:
        return 0
    return bisect_left(remote_events, local_edges[-2])


class Ledger:
    def __init__(self, modified, fault=None):
        self.modified, self.fault = modified, fault
        self.cover = Counter()
        self.accepted, self.delivered, self.canceled = [], [], []
        self.clear()

    def clear(self):
        self.src, self.dst = [], []
        self.writes, self.reads, self.history, self.items, self.charges = [], [], [], [], []

    def outputs(self):
        a, b = len(self.writes), len(self.reads)
        ready = seen(self.src, self.dst) >= 2 and a - seen(self.src, self.reads) < 4
        valid = seen(self.dst, self.src) >= 2 and seen(self.dst, self.writes) > b
        index, value, tag = self.items[b] if valid else (0, 0, 0)
        return dict(space=int(ready), next_id=a % 16, pending=int(valid), head_id=index,
                    level=value, crossed=tag, hits=sum(t for _, _, t in self.charges) % 16,
                    total=sum(v for _, v, t in self.charges
                              if t or not self.modified or self.fault == "all") % 4096)

    def step(self, event, sample, record, pins):
        pre = self.outputs()
        if not pins["rst_n"]:
            self.canceled.extend(self.items[len(self.reads):])
            if pre["pending"]:
                self.cover["reset_visible"] += 1
            if len(self.items)-len(self.reads) == 4:
                self.cover["reset_full"] += 1
            self.clear()
            return self.outputs()
        push = bool(sample and pins["offer"] and pre["space"])
        pop = bool(record and pins["take"] and pre["pending"])
        self.cover.update(simultaneous=int(sample and record), simultaneous_transfer=int(push and pop),
                          blocked_source=int(sample and pins["offer"] and not pre["space"]),
                          blocked_sink=int(record and pre["pending"] and not pins["take"]))
        if sample:
            self.src.append(event)
        if record:
            self.dst.append(event)
        if record and pre["pending"] and (pop or self.fault == "repeat"):
            self.charges.append(self.items[len(self.reads)])
        if pop:
            self.delivered.append(self.items[len(self.reads)])
            self.reads.append(event)
        if push:
            self.history.append(pins["amplitude"])
            item = (len(self.writes) % 16, self.history[-1], marked(self.history, self.modified, self.fault))
            self.writes.append(event)
            self.items.append(item)
            self.accepted.append(item)
        now = self.outputs()
        for pin in ("next_id", "hits", "total"):
            self.cover[pin+"_wrap"] += int(now[pin] < pre[pin])
        self.cover["max_fill"] = max(self.cover["max_fill"], len(self.writes)-len(self.reads))
        return now


def replay(pins, modified=False, fault=None):
    model = Ledger(modified, fault)
    previous, states = None, []
    for i, p in enumerate(pins, 1):
        sample = previous is not None and previous["sample_clk"] == 0 and p["sample_clk"] == 1
        record = previous is not None and previous["log_clk"] == 1 and p["log_clk"] == 0
        states.append(model.step(i, sample, record, p))
        previous = p
    return states, model


def stimulus():
    """A public pin protocol, generated independently of any DUT or author."""
    calendar = []
    model = Ledger(False)
    current = None
    source = iter(LEVELS * 12)

    def tick(sample, record, take=1, reset=False, offer=True):
        nonlocal current
        if reset:
            current = None
        elif offer and current is None:
            current = next(source, None)
        pin = dict(rst_n=int(not reset), offer=int(current is not None), take=take,
                   amplitude=current if current is not None else (len(calendar)*29+41) % 256)
        old = model.outputs()
        for s, r in ((False, False), (sample, record)):
            calendar.append(dict(pin, sample_clk=int(s), log_clk=int(not r)))
            model.step(len(calendar), s, r, pin)
        if sample and old["space"] and not reset:
            current = None

    tick(False, False, reset=True)
    tick(True, False)
    tick(False, False, reset=True)
    for _ in range(4):
        tick(True, True)
    for _ in range(14):
        tick(True, False)
    for _ in range(7):
        tick(False, True, take=0)
    tick(False, False, reset=True)
    source = iter(LEVELS * 12)
    for _ in range(4):
        tick(True, True)
    for _ in range(15):
        tick(True, False)
    for _ in range(12):
        tick(False, True, take=0)
    for _ in range(12):
        tick(False, True)
    for n in range(1200):
        sample = n % 7 not in (1, 5)
        record = n % 5 != 2
        tick(sample, record, take=int(n % 13 not in (0, 1, 2, 6, 7)), offer=n % 11 != 0)
    return calendar
