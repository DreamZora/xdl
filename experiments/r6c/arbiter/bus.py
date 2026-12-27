"""Reconstruct eligible accesses from accepted tickets, without trusting grant pins."""
from collections import Counter
from dataclasses import dataclass

from ..shared import BASE, SIZE, DEBUG, INPUTS


def check(pins, expected, sample, phase):
    for name, want in expected.items():
        got = pins.get(name)
        if got != want:
            raise ValueError(f"sample {sample} {phase}.{name}: expected {want}, got {got}")


@dataclass
class Ticket:
    offered: int
    accepted: int
    fields: dict
    index: int = 0


@dataclass
class Access:
    sample: int
    owner: str
    write: bool
    address: int
    word: int
    mask: int
    last: bool
    issued: int
    status: int = 0
    replied: int | None = None


def histogram(counter):
    return {str(wait): counter[wait] for wait in sorted(counter)}


class Port:
    """Unpaired requests, burst cursor and pending replies for one master."""

    def __init__(self, owner):
        self.owner = owner
        self.prefix = "c_" if owner == "cpu" else "d_"
        self.requests, self.replies, self.held = {}, {}, {}
        self.previous = "w"  # initially prefer a read
        self.channels = {ch: Counter() for ch in ("aw", "w", "ar", "r", "b")}
        self.eligible_wait, self.accepted_to_grant = Counter(), Counter()
        self.request_to_reply = {"read": Counter(), "write": Counter()}
        self.wait = self.wins = 0

    def direction(self):
        ready = set()
        if "ar" in self.requests and "r" not in self.replies:
            ready.add("r")
        if "aw" in self.requests and "w" in self.requests:
            ready.add("w")
        if len(ready) == 2:
            ready.remove(self.previous)
        return next(iter(ready), None)

    def outputs(self):
        out = {}
        for ch in ("ar", "aw", "w"):
            response = "r" if ch == "ar" else "b"
            out[ch+"ready"] = int(ch not in self.requests and response not in self.replies)
        for ch in ("r", "b"):
            a = self.replies.get(ch)
            out[ch+"valid"] = int(a is not None)
            out[ch+"resp"] = a.status if a else 0
        read = self.replies.get("r")
        out["rdata"] = read.word if read else 0
        if self.owner == "dma":
            out.update(rid=0, bid=0, rlast=int(read.last if read else 0))
        return {self.prefix+k: v for k, v in out.items()}

    def peek(self, n, direction, memory):
        writing = direction == "w"
        ticket = self.requests["aw" if writing else "ar"]
        addr = ticket.fields["addr"] + 4*ticket.index
        last = ticket.index == ticket.fields.get("len", 0)
        issued = ticket.offered
        if writing:
            data = self.requests["w"]
            issued = min(issued, data.offered)
            word, mask = data.fields["data"], data.fields["strb"]
            if not mask or data.fields.get("last", 1) != last:
                raise ValueError(f"sample {n} {self.prefix}wstrb/wlast: invalid beat")
        else:
            mask = 0
            word = int.from_bytes(memory[addr-BASE:addr-BASE+4], "little")
        return Access(n, self.owner, writing, addr, word, mask, last, issued)

    def complete(self, access):
        ch = "aw" if access.write else "ar"
        ticket = self.requests[ch]
        self.eligible_wait[self.wait] += 1
        self.wait = 0
        accepted = ticket.accepted
        if access.write:
            # Carry a leading W offer through every beat until the final B.
            ticket.offered = access.issued
            accepted = max(accepted, self.requests.pop("w").accepted)
        self.accepted_to_grant[access.sample - accepted] += 1
        self.previous = "w" if access.write else "r"
        if access.last:
            del self.requests[ch]
        else:
            ticket.index += 1
        if not access.write or access.last:
            self.replies["b" if access.write else "r"] = access

    def observe(self, n, pins, *, size=SIZE):
        for ch in self.channels:
            stem = self.prefix+ch
            valid, ready = pins[stem+"valid"], pins[stem+"ready"]
            if valid not in (0, 1) or ready not in (0, 1):
                raise ValueError(f"sample {n} {stem}: invalid handshake")
            since, prior = self.held.get(ch, (n, {}))
            check(pins, prior, n, "before")
            if not valid:
                continue
            if ch in ("b", "r"):
                if ready:
                    answer = self.replies.pop(ch)
                    answer.replied = n
                    self.channels[ch][n-answer.sample-1] += 1
                    if answer.last:
                        key = "read" if ch == "r" else "write"
                        self.request_to_reply[key][n-answer.issued] += 1
                continue
            fields = ("data", "strb") if ch == "w" else ("addr", "prot")
            if self.owner == "dma":
                fields = ("data", "strb", "last") if ch == "w" else ("addr", "id", "size", "burst", "len")
            payload = {k: pins[stem+k] for k in fields}
            for key, value in payload.items():
                if not isinstance(value, int) or not 0 <= value < 1 << INPUTS[stem+key]:
                    raise ValueError(f"sample {n} {stem+key}: unknown or out of range")
            if not ready:
                self.held[ch] = since, {stem+k: v for k, v in payload.items()} | {stem+"valid": 1}
                continue
            self.held.pop(ch, None)
            if ch != "w":
                if self.owner == "dma":
                    check(payload, dict(size=2, burst=1, id=0), n, stem)
                addr, count = payload["addr"], payload.get("len", 0)+1
                if count > 4 or addr % 4 or not BASE <= addr <= BASE+size-4*count:
                    raise ValueError(f"sample {n} {stem}addr: invalid {count} beats at {addr:#x}")
            self.channels[ch][n-since] += 1
            self.requests[ch] = Ticket(since, n, payload)

    def summary(self):
        return dict(wins=self.wins, channels={k: histogram(c) for k, c in self.channels.items()},
                    eligible_wait=histogram(self.eligible_wait),
                    accepted_to_grant=histogram(self.accepted_to_grant),
                    request_to_reply={k: histogram(c) for k, c in self.request_to_reply.items()})


class Bus:
    def __init__(self, image, inject, *, size=SIZE):
        if size <= 0 or size % 4 or len(image) != size:
            raise ValueError(f"expected {size} bytes of word-aligned shared data")
        self.memory = bytearray(image)
        self.ports = [Port("cpu"), Port("dma")]
        self.priority = self.ports.copy()
        self.accesses = []
        self.collisions = 0
        self.fail_once = inject

    def view(self, n, pins, phase):
        debug = dict.fromkeys(DEBUG, 0)
        candidates = []
        for port in self.priority:
            check(pins, port.outputs(), n, phase)
            direction = port.direction()
            if direction:
                candidates.append((port, direction))
                debug[port.prefix+"req"] = 1
        item = None
        if candidates:
            port, direction = candidates[0]
            item = port.peek(n, direction, self.memory)
            debug.update(grant=1, grant_dma=int(item.owner == "dma"), grant_write=int(item.write),
                         grant_addr=item.address, grant_last=int(item.last))
            if item.write:
                debug.update(wr_fire=1, wr_data=item.word, wr_strb=item.mask)
            else:
                debug.update(rd_fire=1, rd_data=item.word)
        check(pins, debug, n, phase)
        return candidates, item

    def step(self, n, pre, post):
        candidates, item = self.view(n, pre, "before")
        for p in self.ports:
            p.observe(n, pre, size=len(self.memory))
            for _, held in p.held.values():
                check(post, held, n, "after")
        if item:
            owner = candidates[0][0]
            if len(candidates) == 2:
                self.collisions += 1
                owner.wins += 1
                loser = candidates[1][0]
                loser.wait += 1
                if loser.wait > 1:
                    raise ValueError(f"sample {n}: skipped eligible {loser.owner} twice")
            self.priority.remove(owner)
            self.priority.append(owner)
            if item.write:
                for i, byte in enumerate(item.word.to_bytes(4, "little")):
                    if item.mask & (1 << i):
                        self.memory[item.address-BASE+i] = byte
                if item.owner == "dma" and item.last and self.fail_once:
                    item.status = 2
                    self.fail_once = False
            self.accesses.append(item)
            owner.complete(item)
        self.view(n, post, "after")

    def drain(self, n):
        for p in self.ports:
            if p.requests or p.replies or p.held:
                raise ValueError(f"sample {n}: unfinished {p.owner} access")
        if self.fail_once:
            raise ValueError(f"sample {n}: error injection not exercised")
