"""Core32 pin schedule from audited programs. No DUT IR or decoder is consulted."""
from dataclasses import dataclass
from hashlib import sha256
from struct import pack, unpack_from

from ..rv32 import contract
from ..rv32.contract import BASE, SIZE, Commit
from ..rv32.core.live import commit
from ..rv32.core.oracle import retirement

INPUTS = dict(rst=1, awready=1, wready=1, bvalid=1, bresp=2, arready=1,
              rvalid=1, rdata=32, rresp=2)
OUTPUTS = dict(awvalid=1, awaddr=32, awprot=3, wvalid=1, wdata=32, wstrb=4,
               bready=1, arvalid=1, araddr=32, arprot=3, rready=1,
               retire=1, pc=32, insn=32, next_pc=32, rd_we=1, rd=5, rd_data=32,
               mem_addr=32, rmask=4, wmask=4, mem_data=32, fault=3)
IDLE = dict.fromkeys(OUTPUTS, 0)
QUIET = dict.fromkeys(INPUTS, 0)
DATA, CLEAR, ERROR = 0x1000, 0x1004, 0x1008

# The two identical lw zero,4(t0) instructions are on opposite sides of
# a taken branch. Only the second is executed. The last lw faults at 0x1008.
WORDS = (
    0x000012B7, 0x12300313,              # lui t0,1        addi t1,zero,0x123
    0x0062A023, 0x006280A3, 0x00629123,  # sw / sb / sh t1 at offsets 0 / 1 / 2
    0x0002A383, 0x00000463,              # lw t2,0(t0)     beq zero,zero,+8
    0x0042A003, 0x0042A003,              # skipped         executed
    0x0002AE03, 0x0082A003,              # lw t3,0(t0)     lw zero,8(t0)
)
READBACK = 0x01232323


@dataclass(frozen=True)
class Program:
    name: str
    image: bytes
    commits: list[Commit]
    # First faulting transfer: direction, original byte address, strobes,
    # write payload and AXI response. None response denotes local rejection.
    failed: tuple | None = None


def programs():
    path = [0, 1, 2, 3, 4, 5, 6, 8, 9]
    writes = {0: (5, DATA), 1: (6, 0x123), 5: (7, READBACK), 9: (28, 0)}
    memory = {2: ("W", DATA, 15, 0x123), 3: ("W", DATA+1, 2, 0x2300),
              4: ("W", DATA+2, 12, 0x01230000), 5: ("R", DATA, 15, READBACK),
              8: ("R", CLEAR, 15, READBACK), 9: ("R", DATA, 15, 0)}
    commits = [Commit(i, BASE+4*k, WORDS[k], BASE+4*n, writes.get(k), memory.get(k))
               for i, (k, n) in enumerate(zip(path, path[1:]+[10]))]
    yield Program("mmio", pack("<11I", *WORDS), commits, ("R", ERROR, 15, 0, 2))
    for name, insn, transfer in (
        ("write_slverr", 0x0062A423, ("W", ERROR, 15, 0x123, 2)),
        ("read_decerr", 0x00C2A003, ("R", 0x100C, 15, 0, 3)),
        ("write_decerr", 0x0062A623, ("W", 0x100C, 15, 0x123, 3)),
        ("narrow_clear", 0x0052C003, ("R", CLEAR+1, 2, 0, None)),
    ):
        # Start with nonzero device data. A rejected access must preserve it.
        yield Program(name, pack("<4I", *WORDS[:3], insn), commits[:3], transfer)
    jalr = 0x00000067  # jalr zero,0(zero) redirects the next fetch outside RAM
    yield Program("fetch_decerr", pack("<I", jalr), [Commit(0, BASE, jalr, 0)],
                  ("F", 0, 15, 0, 3))
    yield Program("sum", contract.INITIAL, contract.expected())


class Schedule:
    """One entry per pre-edge observation plus its peer stimulus."""
    def __init__(self, program):
        self.pins = []
        self.events = []
        self.writes = 0
        p = program
        for c in p.commits:
            self.fetch(c.pc, c.insn)
            if c.memory:
                self.transfer(c.pc, c.insn, *c.memory)
            retired = retirement(c)
            self.tick({key: retired[key] for key in OUTPUTS if key in retired})
        if p.failed:
            pc = p.commits[-1].next_pc
            fetch = p.failed[0] == "F"
            insn = 0 if fetch else unpack_from("<I", p.image, pc-BASE)[0]
            if not fetch:
                self.fetch(pc, insn)
            self.transfer(pc, insn, *p.failed)
            for _ in range(3):
                self.tick(dict(fault=4 if fetch else 5, pc=pc, insn=insn))
        else:
            self.tick()  # Next local fetch visible after the last retirement.

    def tick(self, pins=None, **stimulus):
        self.pins.append((QUIET | stimulus, IDLE | (pins or {})))

    def fetch(self, pc, word):
        self.transfer(pc, word, "F", pc, 15, word)
        self.tick()  # Decode
        self.tick()  # Execute

    def transfer(self, pc, word, op, addr, mask, value, resp=0):
        self.tick()  # Accept the local request with the AXI bus idle.
        event = dict(pc=pc, insn=word, op=op, addr=addr, mask=mask, value=value,
                     issue=len(self.pins), accepted=None, resp=resp)
        if resp is None:
            self.tick()  # Locally rejected. No AXI VALID or READY.
        else:
            if op == "W":
                # AW first, W first, then simultaneous acceptance.
                aw, w = [(0, 3), (4, 0), (2, 2)][self.writes % 3]
                self.writes += 1
                for t in range(max(aw, w)+1):
                    pins = dict(awvalid=1, awaddr=addr & ~3) if t <= aw else {}
                    if t <= w:
                        pins.update(wvalid=1, wdata=value, wstrb=mask)
                    self.tick(pins, awready=int(t == aw), wready=int(t == w))
            else:
                for wait in reversed(range(1 + len(self.events) % 3)):
                    self.tick(dict(arvalid=1, araddr=addr & ~3, arprot=4 if op == "F" else 0),
                              arready=int(wait == 0))
            event["accepted"] = len(self.pins)
            ready = {"bready" if op == "W" else "rready": 1}
            for _ in range(7 if addr in (CLEAR, ERROR) else len(self.events) % 4):
                self.tick(ready, arready=int(addr == CLEAR))
            if op == "W":
                self.tick(ready, bvalid=1, bresp=resp)
            else:
                self.tick(ready, rvalid=1, rresp=resp, rdata=value)
        event["completed"] = len(self.pins)
        self.events.append(event)


def _plans():
    previous = IDLE
    start = 1
    for program in programs():
        plan = Schedule(program)
        rows = [(dict(QUIET, rst=1), plan.pins[0][1], previous)]
        for (stimulus, before), (_, after) in zip(plan.pins, plan.pins[1:]):
            rows.append((stimulus, after, before))
        previous = rows[-1][1]
        yield program, start, rows, plan.events
        start += len(rows)


def vectors():
    for _, _, rows, _ in _plans():
        yield from rows


def records():
    """Global one-based samples for local issue, bus acceptance and response."""
    result = []
    for program, start, _, events in _plans():
        for event in events:
            for field in ("issue", "accepted", "completed"):
                if event[field] is not None:
                    event[field] += start
            result.append(dict(event, case=program.name))
    return result


class Memory:
    """Reconstruct a target from handshakes, independently of the stimulus."""
    def __init__(self, program):
        self.ram = bytearray(program.image.ljust(SIZE, b"\0"))
        self.image = self.writes = self.clears = 0
        self.aw = self.w = self.reply = None
        self.events = []

    def access(self, n, op, addr, mask=15, data=0):
        if addr % 4 or self.reply is not None:
            raise ValueError(f"sample {n}: unexpected request {op} {addr:#x}")
        write = op == "W"
        code = 0
        if BASE <= addr < BASE+SIZE:
            buf, offset = self.ram, addr - BASE
        elif addr in (DATA, CLEAR) and not (write and addr == CLEAR):
            buf, offset = bytearray(self.image.to_bytes(4, "little")), 0
        else:
            code = 2 if addr in (CLEAR, ERROR) else 3
        if not code:
            if write:
                for lane, byte in enumerate(data.to_bytes(4, "little")):
                    if mask & (1 << lane):
                        buf[offset + lane] = byte
                if addr == DATA and mask:
                    self.writes += 1
                    self.image = int.from_bytes(buf, "little")
            else:
                data = unpack_from("<I", buf, offset)[0]
                if addr == CLEAR:
                    self.image = 0
                    self.clears += 1
        self.reply = ("b", code, 0) if write else ("r", code, data)
        self.events.append((n, op, addr, mask, data, code))

    def step(self, n, pins):
        for ch in ("r", "b"):
            if pins[ch+"valid"] and pins[ch+"ready"]:
                actual = (ch, pins[ch+"resp"], pins["rdata"] if ch == "r" else 0)
                if self.reply != actual:
                    raise ValueError(f"sample {n}: response expected {self.reply}, got {actual}")
                self.reply = None
        if pins["arvalid"] and pins["arready"]:
            op = {4: "F", 0: "R"}.get(pins["arprot"])
            self.access(n, op, pins["araddr"])
        if pins["awvalid"] and pins["awready"]:
            if self.aw is not None or pins["awprot"]:
                raise ValueError(f"sample {n}: bad AW")
            self.aw = pins["awaddr"]
        if pins["wvalid"] and pins["wready"]:
            if self.w is not None:
                raise ValueError(f"sample {n}: repeated W")
            self.w = pins["wstrb"], pins["wdata"]
        if self.aw is not None and self.w is not None:
            self.access(n, "W", self.aw, *self.w)
            self.aw = self.w = None


def audit(rows):
    """Audit actual accepted beats, commits and full RAM, including sentinel bytes."""
    rows = list(rows)
    result = {}
    for p, start, expected, events in _plans():
        end = start + len(expected) - 1
        memory = Memory(p)
        commits = []
        for n, (inputs, after, before) in enumerate(rows[start-1:end], start):
            if inputs["rst"] != (n == start):
                raise ValueError(f"{p.name}: unexpected reset at sample {n}")
            if inputs["rst"]:
                continue
            memory.step(n, inputs | before)
            if before["retire"]:
                commits.append(commit(len(commits), before))
        contract.compare(p.commits, commits)
        transactions = [(start + e["accepted"], e["op"], e["addr"] & ~3, e["mask"],
                         e["value"], e["resp"]) for e in events if e["accepted"] is not None]
        if memory.events != transactions or (memory.aw, memory.w, memory.reply) != (None,)*3:
            raise ValueError(f"{p.name}: transaction history mismatch or unfinished transfer")
        final = contract.FINAL if p.name == "sum" else p.image.ljust(SIZE, b"\0")
        if memory.ram != final:
            raise ValueError(f"{p.name}: RAM mismatch")
        count = {"mmio": (3, 1, 0), "sum": (0, 0, 0), "fetch_decerr": (0, 0, 0)}
        if (memory.writes, memory.clears, memory.image) != count.get(p.name, (1, 0, 0x123)):
            raise ValueError(f"{p.name}: MMIO side effects")
        if end > len(rows) or rows[end-1][1] != expected[-1][1]:
            raise ValueError(f"{p.name}: incorrect final CPU state")
        result[p.name] = dict(start=start, end=end, commits=len(commits),
                              transactions=len(transactions), fault=rows[end-1][1]["fault"],
                              ram_sha256=sha256(memory.ram).hexdigest(),
                              writes=memory.writes, clears=memory.clears, image=memory.image)
    if len(rows) != end:
        raise ValueError("trailing samples")
    return result


def summary():
    return audit(vectors())
