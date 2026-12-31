"""Independent queue and byte model. Build the whole timeline before running Xumi."""
from collections import deque
from dataclasses import dataclass

from . import BASE, SIZE, INPUTS, OUTPUTS

IMAGE = bytes((31*i + (i >> 5)*7 + 19) & 255 for i in range(SIZE))
MASTERS = ("c", "d")


@dataclass
class Burst:
    tag: int
    addresses: deque
    error: bool

    @classmethod
    def accept(cls, p, channel):
        start = p[channel+"addr"]
        count = 1 + p.get(channel+"len", 0)
        valid = (start % 4 == 0 and BASE <= start and start + 4*count <= BASE+SIZE
                 and p.get(channel+"size", 2) == 2 and p.get(channel+"burst", 1) == 1
                 and count <= 4)
        words = deque((start+4*i) & 0xffffffff for i in range(count))
        return cls(p.get(channel+"id", 0), words, not valid)


class Scoreboard:
    def __init__(self):
        self.memory = bytearray(IMAGE)
        self.reset()

    def reset(self):
        # Pending channels and grants disappear. Bytes are persistent.
        self.queues = {k: {} for k in MASTERS}
        self.order = deque(MASTERS)
        self.direction = {k: deque(("r", "w")) for k in MASTERS}
        self.injected = False

    def word(self, offset):
        return int.from_bytes(self.memory[offset:offset+4], "little")

    def observe(self, pins):
        outputs = dict.fromkeys(OUTPUTS, 0)
        if pins["scan"]:
            outputs["probe"] = self.word(pins["scan_addr"]*4)
        ready = {}
        for name, q in self.queues.items():
            for ch in ("aw", "w", "ar"):
                resp = "r" if ch == "ar" else "b"
                outputs[name+"_"+ch+"ready"] = int(ch not in q and resp not in q)
            for ch in ("r", "b"):
                if ch in q:
                    for key, val in q[ch].items():
                        outputs[name+"_"+key] = val
            eligible = {"w": "aw" in q and "w" in q, "r": "ar" in q and "r" not in q}
            ready[name] = next((d for d in self.direction[name] if eligible[d]), None)
            outputs[name+"_req"] = int(ready[name] is not None)
        if pins["scan"] or not any(ready.values()):
            return outputs
        name = next(n for n in self.order if ready[n])
        channel = ready[name]
        q = self.queues[name]
        burst = q["a"+channel]
        addr = burst.addresses[0]
        last = len(burst.addresses) == 1
        error = burst.error
        if channel == "w":
            value, mask, end = q["w"]
            error |= end != last
            if not error and mask:
                outputs.update(wr_fire=1, wr_data=value, wr_strb=mask)
        elif not error:
            outputs.update(rd_fire=1, rd_data=self.word(addr-BASE))
        outputs.update(grant=1, grant_dma=int(name == "d"), grant_write=int(channel == "w"),
                       grant_addr=addr, grant_last=int(last), grant_error=int(error))
        return outputs

    def service(self, p, out):
        name = MASTERS[out["grant_dma"]]
        kind = "w" if out["grant_write"] else "r"
        for order, used in ((self.order, name), (self.direction[name], kind)):
            order.remove(used)
            order.append(used)
        q = self.queues[name]
        burst = q["a"+kind]
        offset = burst.addresses.popleft() - BASE
        if not burst.addresses:
            del q["a"+kind]
        if kind == "r":
            q["r"] = dict(rvalid=1, rresp=2*burst.error, rdata=out["rd_data"])
            if name == "d":
                q["r"].update(rlast=int(not burst.addresses), rid=burst.tag)
        else:
            value, mask, last = q.pop("w")
            burst.error |= last != (not burst.addresses)
            if not burst.error:
                for lane, byte in enumerate(value.to_bytes(4, "little")):
                    if mask >> lane & 1:
                        self.memory[offset+lane] = byte
            if not burst.addresses:
                if name == "d" and p["inject"] and not self.injected:
                    self.injected = burst.error = True
                q["b"] = dict(bvalid=1, bresp=2*burst.error)
                if name == "d":
                    q["b"].update(bid=burst.tag)

    def step(self, p):
        if p["scan"] and not p["rst"]:
            raise ValueError("scan is reserved for reset")
        before = self.observe(p)
        if p["rst"]:
            self.reset()
        else:
            # Remove old replies first. Newly generated ones cannot handshake yet.
            for name, q in self.queues.items():
                for ch in ("r", "b"):
                    if p[name+"_"+ch+"ready"]:
                        q.pop(ch, None)
            if before["grant"]:
                self.service(p, before)
            for name, q in self.queues.items():
                for ch in ("aw", "ar", "w"):
                    key = name+"_"+ch
                    if p[key+"valid"] and before[key+"ready"]:
                        if ch == "w":
                            q[ch] = p[key+"data"], p[key+"strb"], p.get(key+"last", 1)
                        else:
                            q[ch] = Burst.accept(p, key)
        return p, self.observe(p), before


def address(key, offset, count=1, tag=0):
    packet = {"valid": 1, "addr": BASE+offset}
    if key.startswith("d"):
        packet.update(id=tag, len=count-1, size=2, burst=1)
    return {key+field: val for field, val in packet.items()}


def payload(name, data, mask=15, last=1):
    beat = dict(valid=1, data=data, strb=mask)
    if name == "d":
        beat.update(last=last)
    return {name+"_w"+k: v for k, v in beat.items()}


def rows():
    board = Scoreboard()

    def tick(*channels, **controls):
        pins = dict.fromkeys(INPUTS, 0)
        for beat in channels:
            pins.update(beat)
        return board.step(pins | controls)

    def drain(schedule, *, inject=0):
        # Each independent channel holds its offer until accepted. Its timetable
        # specifies the earliest cycle, not an unconditional change of payload.
        queues = {key: deque(packets) for key, packets in schedule.items()}
        for t in range(400):
            drive = [q[0][1] for q in queues.values() if q and q[0][0] <= t]
            row = tick(*drive, inject=inject, c_bready=int(t % 7 in (3, 5)),
                       d_bready=int(t % 9 in (1, 4)), c_rready=int(t % 8 in (0, 3)),
                       d_rready=int(t % 6 in (1, 4)))
            yield row
            for key, q in queues.items():
                if q and q[0][0] <= t and row[2][key+"ready"]:
                    q.popleft()
            if not any(queues.values()) and not any(board.queues.values()):
                return
        raise ValueError("reference did not drain")

    yield tick(rst=1)
    # Four simultaneous operations on one word. Each response stalls.
    yield tick(address("c_ar", 0), address("d_ar", 0, tag=1),
               address("c_aw", 0), address("d_aw", 0, tag=1),
               payload("c", 0x12345678, 5), payload("d", 0xdeadbeef, 10))
    for _ in range(8):
        yield tick()
    yield tick(c_rready=1, d_rready=1, c_bready=1, d_bready=1)

    # CPU AW before W, DMA W before AW, same slots serving 1..4 beat bursts.
    lengths = (4, 3, 1, 2, 4, 2, 1, 3)
    total = sum(lengths)
    yield from drain({
        "c_aw": [(i, address("c_aw", 4*i)) for i in range(total)],
        "c_w": [(i+5, payload("c", 0x31415926+i, i % 16)) for i in range(total)],
        "c_ar": [(i, address("c_ar", 4*i)) for i in range(total)],
        "d_aw": [(i+6, address("d_aw", i*16, count, i % 2)) for i, count in enumerate(lengths)],
        "d_w": [(0, payload("d", 0x55667700+4*i+j, (1 << (1+j))-1, int(j == count-1)))
                for i, count in enumerate(lengths) for j in range(count)],
        "d_ar": [(i, address("d_ar", i*16, count, i % 2)) for i, count in enumerate(lengths)],
    })
    # Refuse the entire crossing burst, detect malformed final beats, then recover.
    yield from drain({
        "c_ar": [(0, address("c_ar", -4)), (1, address("c_ar", 2))],
        "c_aw": [(2, address("c_aw", SIZE))], "c_w": [(0, payload("c", 0xbad))],
        "d_aw": [(0, address("d_aw", SIZE-4, 2, 1)), (1, address("d_aw", 264)),
                 (2, address("d_aw", 268))],
        "d_w": [(0, payload("d", 1, last=0)), (1, payload("d", 2)),
                (2, payload("d", 3, last=0)), (3, payload("d", 4))],
        "d_ar": [(0, address("d_ar", SIZE-12, 4, 1)), (1, address("d_ar", SIZE-4))],
    })
    # B injection changes only the first response. Both writes are persistent.
    yield from drain({
        "d_aw": [(0, address("d_aw", 512, 2, 1)), (0, address("d_aw", 520))],
        "d_w": [(0, payload("d", 0xcafe, last=0)), (0, payload("d", 0xfedcba98, 7)),
                (0, payload("d", 0xdeadbeef))],
    }, inject=1)
    # Reset with a response stalled, another write ready, and a burst unfinished.
    yield tick(address("d_aw", 768, 4), payload("d", 0xabad1dea, last=0), address("c_ar", 0))
    yield tick()
    yield tick()
    yield tick(payload("d", 0x89abcdef, last=0))
    yield tick(rst=1)
    yield tick()
    yield from drain({"d_ar": [(0, address("d_ar", 768, 2))]})
    for i in range(SIZE//4):
        yield tick(rst=1, scan=1, scan_addr=i)
