"""Cycle contract in terms of ordered bits and explicit frame boundaries."""

from collections import deque
from random import Random

from experiments.stage78lang import require, word


WIDTHS = ((1, 1), (1, 8), (8, 1), (3, 8), (8, 3), (5, 7), (17, 5), (65, 9), (7, 65))


class Stream:
    def __init__(self, incoming, outgoing):
        self.incoming = incoming
        self.outgoing = outgoing
        self.capacity = incoming + outgoing - 1
        self.bits = deque()

    def sample(self, rst, ready):
        width = self.outgoing
        size = len(self.bits)
        pending = bool(size and self.bits[-1][1])
        visible = not rst and (pending or size >= width)
        n = min(width, size) if visible else 0
        tail = bool(n and self.bits[n - 1][1])
        data = sum(self.bits[i][0] << i for i in range(n))
        free = self.capacity - size + (n if ready else 0)
        can_write = not rst and free >= self.incoming and (not pending or (tail and ready))
        return dict(ready_in=int(can_write), valid_out=int(visible), data_out=data,
                    count_out=n, last_out=int(tail))

    def step(self, ports, pins):
        if ports["rst"]:
            self.bits.clear()
            return
        if ports["ready_out"]:
            for _ in range(pins["count_out"]):
                self.bits.popleft()
        if ports["valid_in"] and pins["ready_in"]:
            for i in range(self.incoming):
                self.bits.append(((ports["data_in"] >> i) & 1,
                                  ports["last_in"] and i == self.incoming - 1))
        require(len(self.bits) <= self.capacity, "overflow")


def vectors(incoming, outgoing, loop=False):
    """The serial loop also has an independent whole-word delivery scoreboard."""
    source = Stream(incoming, 1 if loop else outgoing)
    sink = Stream(1, outgoing) if loop else None
    inputs = dict(clk=1, rst=1, valid_in=1, data_in=incoming, last_in=1, ready_out=1)
    outputs = dict(ready_in=1, valid_out=1, data_out=outgoing, count_out=outgoing.bit_length(), last_out=1)

    def observe(ports):
        if not sink:
            return source.sample(ports["rst"], ports["ready_out"]), None
        rx = sink.sample(ports["rst"], ports["ready_out"])
        tx = source.sample(ports["rst"], rx["ready_in"])
        return dict(rx, ready_in=tx["ready_in"]), (tx, rx)

    def bits(pins):
        return {k: word(pins[k], w) for k, w in outputs.items()}

    random = Random(incoming * 1000 + outgoing)
    rows, words = [], deque()
    stats = dict(accepted_bits=0, delivered_bits=0, cancelled_bits=0,
                 tails=0, partial=0, replace=0, stalls=0, peak_bits=0)
    held, remaining = None, 0
    for cycle in range(3000):
        # Two isolated last beats, one cancelled while blocked. Then continuous
        # draining with short frames, followed by bursty backpressure.
        reset = cycle in (0, 2, 127, 298)
        consume = int(2 < cycle < 90 or cycle > 900 or (cycle > 95 and random.randrange(4) != 0))
        if reset:
            remaining, held = 0, None
        elif held is None and (remaining or cycle <= 900) and (
                cycle < 90 or cycle > 900 or random.randrange(5)):
            if not remaining:
                remaining = 1 if cycle < 28 else random.randint(1, 13)
            held = (random.getrandbits(incoming), int(remaining == 1))
        data, last = held if held else (random.getrandbits(incoming), random.randrange(2))
        ports = dict(clk=0, rst=int(reset), valid_in=int(held is not None or reset),
                     data_in=data, last_in=last, ready_out=consume)
        pins, pair = observe(ports)
        rows.append((ports, bits(pins)))
        present = len(source.bits) + (len(sink.bits) if sink else 0)
        if reset:
            stats["cancelled_bits"] += present
            words.clear()
        elif pins["valid_out"] and not consume:
            stats["stalls"] += 1
        elif consume and pins["valid_out"]:
            if loop:
                require(words.popleft() == (pins["data_out"], pins["last_out"]), (cycle, pins))
            stats["delivered_bits"] += pins["count_out"]
            stats["tails"] += pins["last_out"]
            stats["partial"] += pins["count_out"] < outgoing
        if ports["valid_in"] and pins["ready_in"]:
            if loop:
                words.append((data, last))
            stats["accepted_bits"] += incoming
            stats["replace"] += consume and pins["last_out"]
            remaining -= 1
            held = None
        if pair:
            tx, rx = pair
            source.step(dict(ports, ready_out=rx["ready_in"]), tx)
            sink.step(dict(ports, valid_in=tx["valid_out"], data_in=tx["data_out"],
                           last_in=tx["last_out"]), rx)
        else:
            source.step(ports, pins)
        after, _ = observe(ports)
        rows.append((dict(ports, clk=1), bits(after)))
        present = len(source.bits) + (len(sink.bits) if sink else 0)
        stats["peak_bits"] = max(stats["peak_bits"], present)
        require(stats["accepted_bits"] == stats["delivered_bits"] + stats["cancelled_bits"] + present,
                (cycle, stats))
        if cycle > 900 and not present and not remaining:
            break
    require(not words and not present and not remaining, "incomplete drain")
    for key in ("tails", "stalls", "cancelled_bits"):
        require(stats[key], (key, stats))
    if not loop:
        require(stats["replace"] and (incoming % outgoing == 0 or stats["partial"]), stats)
    return inputs, outputs, rows, stats
