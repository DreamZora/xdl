"""Schedule committed samples, grants and consumer-visible timestamps independently."""
from collections import deque
from pathlib import Path
import json

from experiments.stage78lang import require

HERE = Path(__file__).resolve().parent
# Capacity, first-delivery latency, spacing for uninterrupted service, state budget.
MODES = {"direct": (0, 0, 1, 20), "cut": (3, 2, 1, 50),
         "lanes": (2, 0, 1, 40), "cross": (1, 4, 7, 48)}
OUTPUTS = dict(ready=2, grant=2, sample=8, active=1, final_item=1, frame_sum=8, echo=8)


def inputs(mode):
    pins = dict(clk=1, rst=1, samples=16, valid=2, last=2, take=1, side=8)
    return pins | dict(aux=1, arst=1) if mode == "cross" else pins


# Each nonempty tuple is one frame. Source i sends frames in order.
FRAMES = (((247, 31, 9), (1,), (34, 56), (89, 144)),
          ((83, 41), (2, 7, 4), (98,), (99, 137)))


class Consumer:
    def __init__(self, mode):
        self.mode = mode
        self.tx = self.rx = self.next_send = self.first_lane = 0
        self.owner = None
        self.echo = self.partial = 0
        self.pending = deque()   # (earliest consumer edge, sample with end marker)
        self.held = {}           # any items buffered ahead of arbitration

    def pins(self, offers, take):
        available = offers | self.held
        order = [self.owner] if self.owner is not None else [self.first_lane, 1-self.first_lane]
        lane = next((i for i in order if i in available), None)
        grant = 0 if lane is None else 1 << lane
        item = available.get(lane)
        if self.mode == "cut":
            ready = grant if len(self.pending) < 3 else 0
        elif self.mode == "cross":
            ready = grant if not self.pending and self.tx >= self.next_send else 0
        elif self.mode == "lanes":
            ready = sum(1 << i for i in (0, 1) if i not in self.held)
        else:
            ready = grant if take else 0
        out = item
        if self.mode in ("cut", "cross"):
            out = self.pending[0][1] if self.pending and self.pending[0][0] <= self.rx else None
        data, tail = out or (0, 0)
        return lane, item, dict(ready=ready, grant=grant, echo=self.echo, sample=data,
                                active=int(out is not None), final_item=tail,
                                frame_sum=(data+self.partial) % 256 if tail else 0)

    def step(self, offers, take, side, tx_edge, rx_edge):
        lane, item, before = self.pins(offers, take)
        consumed = rx_edge and take and before["active"]
        if consumed:
            self.partial = (self.partial + before["sample"]) % 256 if not before["final_item"] else 0
            if self.pending:
                self.pending.popleft()
                # The reply must traverse two future source edges; simultaneous
                # edges cannot see each other's newly produced values.
                self.next_send = self.tx + tx_edge + 2
        if tx_edge:
            self.echo = side
            if self.mode == "lanes":
                self.held.update({i: v for i, v in offers.items() if i not in self.held})
                if consumed:
                    del self.held[lane]
                admitted = consumed
            else:
                admitted = bool(before["ready"])
                if admitted and self.mode != "direct":
                    delay = 2 if self.mode == "cut" else rx_edge + 3
                    self.pending.append((self.rx + delay, item))
            if item is not None:
                if admitted and item[1]:
                    self.owner = None
                    self.first_lane = 1-lane
                else:
                    self.owner = lane
        self.tx += tx_edge
        self.rx += rx_edge
        return before, self.pins(offers, take)[2]


def suite(mode):
    capacity, latency, spacing, _ = MODES[mode]
    crossed = mode == "cross"
    rows = []
    tests = {}

    def emit(pins, tx_edge, rx_edge, before, after):
        low = dict(clk=0, **pins)
        high = dict(clk=int(tx_edge), **pins)
        if crossed:
            low.update(aux=0, arst=pins["rst"])
            high.update(aux=int(rx_edge), arst=pins["rst"])
        rows.extend([dict(inputs=low, expect=before), dict(inputs=high, expect=after)])

    def reset(before):
        model = Consumer(mode)
        emit(dict(rst=1, samples=0, valid=0, last=0, take=0, side=0),
             True, True, before, model.pins({}, 0)[2])
        return model

    # Before the first synchronous clear only unbuffered invalid lanes are known.
    initial = dict.fromkeys(OUTPUTS)
    if mode != "lanes":
        initial.update(ready=0, grant=0)
    if mode == "direct":
        initial.update(sample=0, active=0, final_item=0, frame_sum=0)
    model = reset(initial)
    cases = [("full", 1, 1), ("held", 1, 1)]
    if crossed:
        cases.extend([("fast", 2, 3), ("slow", 3, 2)])

    for name, send_period, read_period in cases:
        lanes = [deque((data, int(pos+1 == len(frame))) for frame in stream
                       for pos, data in enumerate(frame)) for stream in FRAMES]
        accepted, delivered, tail_sums = [], [], []
        gap_until = [0, 0]
        for tick in range(1024):
            tx, rx = tick % send_period == 0, tick % read_period == 0
            if not (tx or rx):
                continue
            take = int(name == "full" or (tick >= 8 and model.rx % 13 not in (2, 3, 9)))
            offers = {i: queue[0] for i, queue in enumerate(lanes)
                      if queue and model.tx >= gap_until[i]}
            pins = dict(rst=0, take=take, side=(tick*23+197) % 256,
                        samples=sum(v << (8*i) for i, (v, _) in offers.items()),
                        valid=sum(1 << i for i in offers),
                        last=sum(last << i for i, (_, last) in offers.items()))
            before, after = model.step(offers, take, pins["side"], tx, rx)
            emit(pins, tx, rx, before, after)
            if tx:
                for i in offers:
                    if before["ready"] & (1 << i):
                        lanes[i].popleft()
                        accepted.append(tick)
                        if name != "full" and len(lanes[i]) == 7:
                            gap_until[i] = model.tx + 2
            if rx and take and before["active"]:
                delivered.append((tick, before["sample"]))
                if before["final_item"]:
                    tail_sums.append(before["frame_sum"])
            if len(delivered) == 16:
                require(not any(lanes) and not model.pending and not model.held, name)
                break
        else:
            raise ValueError(f"{mode} {name} did not drain")

        # Frame order is independent of the internal buffering and read clock.
        frames = [f for pair in zip(*FRAMES) for f in pair]
        require([v for _, v in delivered] == [v for f in frames for v in f], (mode, name, delivered))
        require(tail_sums == [sum(f) % 256 for f in frames], (mode, name, tail_sums))
        if name == "full":
            require([t for t, _ in delivered] == [latency+i*spacing for i in range(16)], delivered)
        if name == "held":
            require(sum(t < 8 for t in accepted) == capacity, accepted)
        tests[name] = dict(admit=accepted, retire=[t for t, _ in delivered], sums=tail_sums)
        model = reset(model.pins({}, 0)[2])

    # Cancel during a held non-terminal packet, then independently check empty output.
    offers = {1: (55, 0)}
    for n in range(2):
        before, after = model.step(offers, 0, 10, True, True)
        emit(dict(rst=0, take=0, side=10, samples=55 << 8, valid=2, last=0),
             True, True, before, after)
        if before["ready"] & 2:
            break
    reset(model.pins({}, 0)[2])
    return rows, tests


def encode(rows):
    return "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows)


if __name__ == "__main__":
    for mode in MODES:
        rows, tests = suite(mode)
        (HERE/(mode+".jsonl")).write_text(encode(rows))
        print(mode, len(rows), tests)
