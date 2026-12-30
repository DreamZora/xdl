"""A command, two captured groups and their delivery dates. No design inputs."""
from collections import deque
from functools import reduce
from operator import xor

from experiments.stage78lang import require

INPUTS = dict(clk=1, sense_clk=1, rst=1, sense_rst=1, req=1, who=1, addr=8, tag=7,
              temp=16, volts=16, take=1)
OUTPUTS = dict(ready=1, denied=1, capture=1, grant=2, sent=2, active=1, tail=1, payload=8)
STATION = OUTPUTS | dict(pulse=1, code=8)
# host identity, exact byte address, host and sensor periods
POLICY = {"red": (1, 0x54, 2, 5), "blue": (0, 0xa4, 5, 2)}


class Slot:
    """Count elapsed edges in each domain; no toggles or synchronizer model."""

    def __init__(self):
        self.data = None
        self.visible = self.reusable = 0

    def ready(self, tx):
        return self.data is None and tx >= self.reusable

    def valid(self, rx):
        return self.data is not None and rx >= self.visible

    def enter(self, data, rx):
        self.data = data
        self.visible = rx + 3

    def leave(self, tx):
        data, self.data = self.data, None
        self.reusable = tx + 2
        return data


class Model:
    def __init__(self, config, original):
        self.owner, self.address = POLICY[config][:2]
        self.original = original
        self.checksum = sum if config == "red" else lambda items: reduce(xor, items)
        self.commands, self.replies = Slot(), Slot()
        self.bytes = deque()
        self.received = []
        self.host = self.sense = self.pulse = self.code = 0

    def pins(self, p):
        forbidden = (p["who"], p["addr"]) != (self.owner, self.address)
        capture = self.commands.valid(self.sense) and not self.bytes
        grant = self.bytes[0][0] if self.bytes else 0
        active = self.replies.valid(self.host)
        payload, tail = self.replies.data if active else (0, 0)
        return dict(ready=int(forbidden or self.commands.ready(self.host)),
                    denied=int(forbidden and p["req"]), capture=int(capture),
                    grant=grant, sent=grant if self.replies.ready(self.sense) else 0,
                    active=int(active), tail=tail, payload=payload, pulse=self.pulse, code=self.code)

    def step(self, p, old):
        # A coincident edge counts neither towards a new arrival nor a new credit.
        self.host += p["clk"]
        self.sense += p["sense_clk"]
        if p["clk"]:
            if p["req"] and old["ready"] and not old["denied"]:
                self.commands.enter(p["tag"], self.sense)
            self.pulse = 0
            if old["active"] and p["take"]:
                payload, tail = self.replies.leave(self.sense)
                self.received.append(payload)
                if tail:
                    self.code = self.checksum(self.received) % 256
                    self.received.clear()
                    self.pulse = 1
        if p["sense_clk"]:
            if old["capture"]:
                tag = self.commands.leave(self.host)
                for lane, reading in enumerate((p["temp"], p["volts"])):
                    data = [tag | lane << 7, reading % 256]
                    if not self.original:
                        data.append(reading // 256)
                    self.bytes.extend((1 << lane, b, int(i == len(data)-1))
                                      for i, b in enumerate(data))
            if old["sent"]:
                lane, payload, tail = self.bytes.popleft()
                require(lane == old["sent"], lane)
                self.replies.enter((payload, tail), self.host)


def suite(config, *, original=False, station=False):
    owner, address, host, sense = POLICY[config]
    model = Model(config, original)
    rows = []

    def view(p):
        result = model.pins(p)
        return result if station else {key: result[key] for key in OUTPUTS}

    def edge(t, h=True, s=True, *, reset=False, command=None, take=True):
        nonlocal model
        who, addr, tag = command or (owner, address, 0)
        p = dict(clk=int(h), sense_clk=int(s), rst=int(reset), sense_rst=int(reset),
                 req=int(command is not None), who=who, addr=addr, tag=tag,
                 temp=(0xa731 + 403*t) % 65536, volts=(0x7eb6 - 713*t) % 65536, take=int(take))
        before = view(p)
        rows.append((t, p | dict(clk=0, sense_clk=0), before if t else None))
        if reset:
            model = Model(config, original)
        else:
            model.step(p, before)
        rows.append((t, p, view(p)))
        return before

    # Both clocks in phase: no stalls. Also deny an access while a tag is in flight.
    edge(0, reset=True)
    for t in range(1, 51):
        edge(t, command={1: (owner, address, 61), 2: (1-owner, address, 62)}.get(t))

    # Queue another capture before the previous one completes. Hold each denied
    # or pending request until accepted. Backpressure depends only on this oracle.
    edge(60, reset=True)
    requests = deque([(owner, address + 1, 9), (1-owner, address, 10),
                      (owner, address, 17), (1-owner, address, 42),
                      (owner, address, 127), (owner, address, 0)])
    size = 2 if original else 3
    stalls = {0: 2, 1: 3, 2: 3, 2*size-1: 5, 6*size-1: 2}
    delivered = 0
    for tick in range(1, 640):
        h = tick % host == 0 and not 120 <= tick < 140
        s = tick % sense == 0 and not 5 <= tick < 40
        if not (h or s):
            continue
        blocked = stalls.get(delivered, 0) > 0
        old = edge(60 + tick, h, s, command=requests[0] if requests else None, take=not blocked)
        if h and requests and old["ready"]:
            requests.popleft()
        if h and old["active"]:
            if blocked:
                stalls[delivered] -= 1
            else:
                delivered += 1
        if delivered == 6*size:
            break
    require(delivered == 6*size and not any(stalls.values()) and not requests, (config, stalls))

    # Empty an unexecuted ticket, then cancel a partially received group.
    edge(700, reset=True)
    edge(700 + host, s=False, command=(owner, address, 11))
    edge(710, reset=True)
    for start, stop, ticket in ((710, 800, 12), (800, 1000, 13)):
        if start == 800:
            edge(start, reset=True)
        received = 0
        for t in range(start + 1, stop):
            h, s = (t-start) % host == 0, (t-start) % sense == 0
            if not (h or s):
                continue
            take = ticket == 13 or received == 0
            command = (owner, address, ticket) if t == start + host else None
            old = edge(t, h, s, command=command, take=take)
            if h and take and old["active"]:
                received += 1
        require(received == (1 if ticket == 12 else 2*size), (ticket, received))
    return rows
