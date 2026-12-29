"""Event-level reference: unbounded serial numbers, no binary/Gray pointer model."""
from collections import Counter, deque
from random import Random


def ports(upgrade):
    fields = dict(data=8)
    if upgrade:
        fields.update(tag=6, error=1, last=1)
    ins = dict(clk_src=1, clk_dst=1, rst_n=1, va=1, vb=1, stop=1, take=1)
    for side in ("a", "b"):
        ins.update({f"{side}_{name}": w for name, w in fields.items()})
    return ins, dict(ra=1, rb=1, valid=1, **fields)


class Recorder:
    def __init__(self):
        self.cache = [None, None]
        self.prefer = 0
        self.pipe = None
        self.cross = deque()
        self.store = deque()
        self.age = [0, 0]
        # (peer released, total peer completions) as of two local edges ago.
        self.history = [deque([(False, 0)] * 2) for _ in range(2)]
        self.totals = [0, 0]

    def controls(self, stop, take):
        writer, reader = self.history[0][0], self.history[1][0]
        write = self.pipe is not None and writer[0] and self.totals[0] - writer[1] < 2
        read = reader[0] and self.totals[1] < reader[1] and (take or len(self.store) < 2)
        choice = self.prefer if self.cache[self.prefer] is not None else 1 - self.prefer
        grant = choice if self.cache[choice] is not None else None
        move = grant if not stop and (self.pipe is None or write) else None
        ready = [int(self.cache[i] is None or move == i) for i in (0, 1)]
        return write, read, grant, move, ready

    def sample(self, stop, take):
        ra, rb = self.controls(stop, take)[-1]
        word = self.store[0][1] if self.store else (0, 0, 0, 0)
        return dict(ra=ra, rb=rb, valid=int(bool(self.store)),
                    **dict(zip(("data", "tag", "error", "last"), word)))

    def edge(self, pulses, stop, take, offers, stats, accepted, ordered):
        write, read, grant, move, ready = self.controls(stop, take)
        for i, pulse in enumerate(pulses):
            if pulse and self.age[i] >= 2:
                self.history[i].append((self.age[1-i] >= 2, self.totals[1-i]))
                self.history[i].popleft()
        if pulses[1] and self.age[1] >= 2:
            if take and self.store:
                if read and len(self.store) == 2:
                    stats["full_replace"] += 1
                if self.store.popleft() != ordered.popleft():
                    raise ValueError("destination FIFO reordered deliveries")
                stats["delivered"] += 1
            if read:
                self.store.append(self.cross.popleft())
                self.totals[1] += 1
        if pulses[0] and self.age[0] >= 2:
            if write:
                self.cross.append(self.pipe)
                self.pipe = None
                self.totals[0] += 1
            if grant is not None:
                if grant != self.prefer and move is None and offers[self.prefer] is not None:
                    stats["locked_late_arrivals"] += 1
                self.prefer = grant if move is None else 1 - grant
                if move is None and all(self.cache):
                    stats["contended_stall"] += 1
            if move is not None:
                self.pipe = self.cache[move]
                if self.pipe != accepted[move].popleft():
                    raise ValueError(f"cache {move} violated acceptance order")
                ordered.append(self.pipe)
                self.cache[move] = None
            for i in (0, 1):
                if ready[i] and offers[i] is not None:
                    accepted[i].append(offers[i])
                    self.cache[i] = offers[i]
                    offers[i] = None
                    stats["accepted"] += 1
                    if move == i:
                        stats["cache_replace"] += 1
        for i, pulse in enumerate(pulses):
            self.age[i] += pulse


def schedule(hidden):
    # Public and withheld runs have distinct reset, stop and clock schedules.
    if not hidden:
        for i in range(120):
            yield i not in (0, 52), True, True, 7 <= i <= 10, i > 18 and i % 5 != 1, i < 78
        return
    for i in range(3000):
        run = i not in (0, 2, 61, 62, 209, 414, 801, 1431, 1923, 2357)
        src = (i < 360 or i % 3 != 1) and not 203 <= i < 252 and i != 414
        dst = (i < 360 or i % 5 < 2) and not (46 <= i < 97 or 394 <= i < 457)
        stop = i % 19 in (6, 7, 8, 16) or 591 <= i < 645
        take = (i > 30 and i % 11 < 7 and not 761 <= i < 875)
        drain = i >= 2850
        yield run, src, dst, stop and not drain, take or drain, not drain


def trace(upgrade, hidden):
    stats = Counter()
    rng = Random(8249 if hidden else 351)
    rows = []
    serial = 0
    for run, src, dst, stop, take, inject in schedule(hidden):
        if not run:
            stats["cancelled"] = stats["accepted"] - stats["delivered"]
            dut = Recorder()
            offers = [None, None]
            accepted = [deque(), deque()]
            ordered = deque()
            stats["resets"] += 1
        inputs = dict(clk_src=int(src), clk_dst=int(dst), rst_n=int(run),
                      stop=int(stop), take=int(take))
        stats["both"] += src and dst
        for i, side in enumerate(("a", "b")):
            if offers[i] is None and inject and dut.age[0] >= 2 and rng.randrange(5):
                serial += 1
                # Repeated data, unrelated metadata and every one-hot bit.
                word = (rng.randrange(8) if serial % 3 else rng.randrange(256),
                        rng.randrange(64), rng.randrange(2), rng.randrange(2))
                if hidden and 112 <= serial < 128:
                    value = 1 << (serial - 112)
                    word = (value & 255, (value >> 8) & 63, (value >> 14) & 1, value >> 15)
                offers[i] = (serial, word)
            inputs["v" + side] = int(offers[i] is not None)
            word = offers[i][1] if offers[i] is not None else (253, 33, 1, 1)
            for field, value in zip(("data", "tag", "error", "last"), word):
                if upgrade or field == "data":
                    inputs[f"{side}_{field}"] = value
        before = dut.sample(stop, take)
        if run:
            dut.edge((src, dst), stop, take, offers, stats, accepted, ordered)
        after = dut.sample(stop, take)
        if not upgrade:
            for phase in (before, after):
                for name in ("tag", "error", "last"):
                    del phase[name]
        rows.append((inputs, before, after))
    if hidden:
        assert stats["locked_late_arrivals"]
    assert not (any(offers) or any(accepted) or ordered)
    assert stats["accepted"] == stats["delivered"] + stats["cancelled"]
    assert stats["cache_replace"] and stats["full_replace"] and stats["contended_stall"]
    return rows, stats
