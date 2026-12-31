"""Single-issue pin schedule from audited commits, independent of Xumi and instruction decode."""

from dataclasses import dataclass
from hashlib import sha256
import random
from struct import pack, unpack_from

from .. import contract
from ..contract import BASE, DATA, SIZE, Commit
from . import variants

INPUTS = dict(rst=1, req_ready=1, rsp_valid=1, rsp_error=1, rdata=32)
OUTPUTS = dict(req_valid=1, fetch=1, addr=32, write_en=1, size_code=2, strb=4,
               wdata=32, rsp_ready=1, retire=1, pc=32, insn=32, next_pc=32,
               rd_we=1, rd=5, rd_data=32, mem_addr=32, rmask=4, wmask=4,
               mem_data=32, fault=3)
CHILDREN = dict(dec="Decode32", imm="Imm32", regs="RegFile", alu="Alu32", lane="Lane32")
GRAPH = {"Core32": CHILDREN, **{name: {} for name in CHILDREN.values()}}
IDLE = dict.fromkeys(OUTPUTS, 0)
RESPONSE = dict(IDLE, rsp_ready=1)
RESET = dict.fromkeys(INPUTS, 0) | {"rst": 1}
SEED = 0x32C0


def request(addr, *, fetch=0, write=0, value=0, mask=15):
    return dict(IDLE, req_valid=1, fetch=fetch, addr=addr, write_en=write,
                size_code={1: 0, 2: 1, 4: 2}[mask.bit_count()], strb=mask, wdata=value)


def retirement(c):
    rd, data = c.write or (0, 0)
    op, addr, mask, value = c.memory or ("", 0, 0, 0)
    return dict(IDLE, retire=1, pc=c.pc, insn=c.insn, next_pc=c.next_pc,
                rd_we=int(c.write is not None), rd=rd, rd_data=data, mem_addr=addr,
                rmask=mask if op == "R" else 0, wmask=mask if op == "W" else 0,
                mem_data=value)


@dataclass(frozen=True)
class Case:
    name: str
    image: bytes
    final: bytes
    commits: list[Commit]
    seed: int = 0
    fault: int = 0
    # Reset during an initial fetch stall, or on the first store response.
    cancel: str = ""
    # Out-of-range accesses fail unconditionally. R2 can also inject an
    # error at an in-range address without changing the RAM contents.
    inject_error: int | None = None
    failed_request: dict | None = None
    max_samples: int = 512


def cases(image=contract.INITIAL):
    if image != contract.INITIAL:
        raise ValueError("program differs from the R0 load image")
    for name, initial, final, commits in (
        ("sum", image.ljust(SIZE, b"\0"), contract.FINAL, contract.expected()),
        ("edges", variants.IMAGE, variants.FINAL, variants.expected()),
    ):
        yield Case(name, initial, final, commits)
        yield Case(name + "_wait", initial, final, commits, SEED)

    # A successful LUI is followed by one offending instruction. No store
    # (including the rejected, aligned SW) may change the sentinel.
    for name, insn, fault in (
        ("unsupported", 0x0000100F, 1),  # FENCE.I requires Zifencei
        ("illegal", 0xFFFFFFFF, 1),
        ("branch_align", 0x00029163, 2),  # bne x5, x0, +2
        ("load_align", 0x1022AE03, 3),    # lw x28, 258(x5)
        ("store_align", 0x1002A0A3, 3),   # sw x0, 257(x5)
        ("fetch_error", 0, 4),
        ("load_error", 0x1002AE03, 5),
        ("store_error", 0x1002A023, 5),
    ):
        data = (image[:4] + pack("<I", insn) + image[8:]).ljust(SIZE, b"\0")
        yield Case(name, data, data, contract.expected()[:1], fault=fault,
                   inject_error=BASE+4 if fault == 4 else DATA if fault == 5 else None,
                   failed_request=request(DATA, write=int(name == "store_error")) if fault == 5 else None)

    # bne x0, x0, +2 must fall through even with a misaligned potential target.
    branch = 0x00001163
    data = pack("<II", branch, 0xFFFFFFFF).ljust(SIZE, b"\0")
    yield Case("not_taken", data, data, [Commit(0, BASE, branch, BASE+4)], fault=1)

    # Reset after the first store acceptance, simultaneously with its response.
    initial = image.ljust(SIZE, b"\0")
    yield Case("cancel_store", initial, initial[:256] + pack("<I", 15) + initial[260:],
               contract.expected()[:18], cancel="store")
    for phase in ("request", "response"):
        yield Case("cancel_" + phase, initial, initial, [], seed=3, cancel=phase)


def phases(case):
    """Pre-edge outputs for a transfer with no extra wait cycles."""
    if case.cancel in ("request", "response"):
        yield request(BASE, fetch=1)
        if case.cancel == "response":
            yield RESPONSE
        return
    for c in case.commits:
        yield request(c.pc, fetch=1)
        yield RESPONSE
        yield IDLE  # decode
        yield IDLE  # execute
        if c.memory:
            op, addr, mask, value = c.memory
            yield request(addr, write=int(op == "W"), value=value if op == "W" else 0, mask=mask)
            yield RESPONSE
        yield retirement(c)

    pc = case.commits[-1].next_pc if case.commits else BASE
    if case.fault or case.cancel:
        insn = 0 if case.fault == 4 else unpack_from("<I", case.final, pc - BASE)[0]
        yield request(pc, fetch=1)
        yield RESPONSE
        if case.fault != 4:
            yield IDLE
            yield IDLE
        if case.cancel:
            yield request(DATA, write=1, value=15)
            yield RESPONSE  # reset on this edge
        elif case.fault == 5:
            if case.failed_request is None:
                raise ValueError("missing rejected data request")
            yield case.failed_request
            yield RESPONSE
        if case.fault:
            for _ in range(3):
                yield dict(IDLE, fault=case.fault, pc=pc, insn=insn)
    else:
        yield request(pc, fetch=1)  # visible after last retirement, not transferred


class Memory:
    """One outstanding request. Only accepted writes update the byte array."""

    def __init__(self, case):
        self.case = case
        self.ram = bytearray(case.image)
        self.random = random.Random(case.seed)
        self.pending = None
        self.held = None
        self.wait = self.delay()
        self.events = []
        self.stalls = [0, 0]

    def delay(self):
        return self.random.randrange(6) if self.case.seed else 0

    def step(self, pins, reset=False):
        # Vary both invalid data and error to expose use before rsp_valid.
        data = self.random.getrandbits(32)
        inputs = dict(rst=int(reset), req_ready=0, rsp_valid=0,
                      rsp_error=data & 1, rdata=data)
        if reset:
            # Reset wins over either handshake. Do not undo an earlier write.
            if self.pending is not None and not self.wait:
                inputs.update(rsp_valid=1, rsp_error=self.pending[0], rdata=self.pending[1])
            self.pending = self.held = None
            self.wait = self.delay()
            return inputs
        if self.pending is not None:
            if pins["req_valid"]:
                raise ValueError("second request before completion")
            if self.wait:
                self.wait -= 1
                self.stalls[1] += 1
            else:
                error, value = self.pending
                inputs.update(rsp_valid=1, rsp_error=error, rdata=value)
                if pins["rsp_ready"]:
                    self.pending = None
                    self.wait = self.delay()
            return inputs
        if self.held is not None and self.held != pins:
            raise ValueError("request changed while blocked")
        if not pins["req_valid"]:
            return inputs
        if self.wait:
            self.held = pins.copy()
            self.wait -= 1
            self.stalls[0] += 1
            return inputs
        self.held = None
        inputs["req_ready"] = 1
        addr = pins["addr"]
        offset = addr - BASE
        width = 1 << pins["size_code"]
        lane = addr % 4
        mask = ((1 << width) - 1) << lane
        if (width > 4 or addr % width or pins["strb"] != mask or
                (pins["fetch"] and (pins["write_en"] or width != 4))):
            raise ValueError(f"bad transfer: {pins}")
        op = "F" if pins["fetch"] else "W" if pins["write_en"] else "R"
        outside = not 0 <= offset <= SIZE-width
        error = outside or addr == self.case.inject_error
        region = slice(offset, offset+width)
        value = 0 if outside else int.from_bytes(self.ram[region], "little") << (8*lane)
        if op == "W" and not error:
            self.ram[region] = pins["wdata"].to_bytes(4, "little")[lane:lane+width]
        self.events.append((op, addr, pins["wdata"] if op == "W" else value, error))
        if self.case.seed and op == "R" and width < 4:
            # Only the selected lanes are defined. Exercise the CPU mask
            # separately from load sign extension, even for reads into x0.
            active = ((1 << (8*width))-1) << (8*lane)
            value |= data & ~active
        self.pending = int(error), value if op != "W" and not error else data
        self.wait = self.delay()
        return inputs

    def finish(self):
        if self.pending is not None or self.held is not None or self.ram != self.case.final:
            raise ValueError(f"{self.case.name}: outstanding request or wrong final RAM")
        return dict(ram_sha256=sha256(self.ram).hexdigest(), requests=len(self.events),
                    stalls=self.stalls, data=[e for e in self.events if e[0] != "F"])


def vectors(case, previous):
    """Repeat stalled phases, bounding the whole run even if a response is lost."""
    memory = Memory(case)
    plan = list(phases(case))
    rows = [(RESET, plan[0], previous)]
    for index, (pins, following) in enumerate(zip(plan, plan[1:])):
        while True:
            if len(rows) >= case.max_samples:
                raise ValueError(f"{case.name}: timeout at phase {index}")
            inputs = memory.step(pins)
            blocked = ((pins["req_valid"] and not inputs["req_ready"]) or
                       (pins["rsp_ready"] and not inputs["rsp_valid"]))
            rows.append((inputs, pins if blocked else following, pins))
            if not blocked:
                break
    if case.cancel == "request":
        rows.append((memory.step(plan[-1]), plan[-1], plan[-1]))
    if case.cancel:
        rows.append((memory.step(plan[-1], reset=True), plan[0], plan[-1]))
    return rows, memory.finish()
