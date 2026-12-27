"""Synthetic independently driven memory with injected failures and cancellations."""
from . import INPUTS, RAM, ROM
from .model import Cache


def pattern(addr):
    return ((addr >> 2) * 0x9e3779b1 + 0x12345678) & 0xffffffff


class Bench:
    def __init__(self, **flags):
        self.cache = Cache()
        self.base = dict.fromkeys(INPUTS, 0) | dict(i_on=1) | flags
        self.rows = []
        self.memory = {}
        self.tick(rst=1)

    def tick(self, **changes):
        row = self.cache.step(self.base | changes)
        self.rows.append(row)
        return row[2]

    def access(self, op, addr, value=0, *, fail=0, reset=0, **policy):
        row = self.tick(req_valid=1, addr=addr, req_data=value, write_en=int(op == "W"),
                        fetch=int(op == "F"), **policy)
        if not row["req_ready"]:
            raise ValueError("unexpected stall at idle")
        transactions = []
        for _ in range(100):
            out = self.cache.out
            if out["rsp_valid"]:
                self.tick()
                self.tick(rsp_ready=1)
                if out["rsp_error"] != int(bool(fail)):
                    raise ValueError(f"unexpected reply for {op} {addr:#x}")
                return out["rsp_data"], transactions
            if not out["m_req_valid"]:
                self.tick()
                continue
            kind = "W" if out["m_write_en"] else "F" if out["m_fetch"] else "R"
            at = out["m_addr"]
            transactions.append((kind, at))
            if len(transactions) % 2:
                self.tick()
            self.tick(m_req_ready=1)
            error = int(len(transactions) == fail)
            if kind == "W":
                self.memory[at] = out["m_req_data"]
            self.tick()
            cancel = int(len(transactions) == reset)
            self.tick(m_rsp_valid=1, m_rsp_data=self.memory.get(at, pattern(at)),
                      m_rsp_error=error, rst=cancel)
            if cancel:
                return None, transactions
        raise ValueError("missing response")


def line(op, addr):
    return [(op, (addr & ~15)+4*i) for i in range(4)]


def instructions():
    b = Bench()
    for i, offset in enumerate((12, 0, 4, 8, 12, 16, 4, 32)):
        addr = ROM+offset
        expected = line("F", addr) if i in (0, 5, 7) else []
        if b.access("F", addr) != (pattern(addr), expected):
            raise ValueError("instruction hit or conflict mismatch")
    for beat in range(1, 5):
        if b.access("F", ROM, fail=beat) != (0, line("F", ROM)[:beat]):
            raise ValueError("wrong error or continued fill")
        if b.access("F", ROM+32) != (pattern(ROM+32), []):
            raise ValueError("failed fill corrupted victim")
    b.access("F", ROM, reset=3)
    if b.access("F", ROM+32) != (pattern(ROM+32), line("F", ROM+32)):
        raise ValueError("reset retained line")
    return b.rows


def uncached():
    b = Bench(i_on=0)
    for addr in (ROM, ROM, ROM+1020):
        if b.access("F", addr) != (pattern(addr), [("F", addr)]):
            raise ValueError("disabled instruction cache did not bypass")
    return b.rows


def writeback():
    b = Bench(d_on=1, cache_dma=1)
    for i in range(4):
        addr = RAM + 4*i
        _, bus = b.access("W", addr, 123+i)
        if bus != (line("R", addr) if i == 0 else []):
            raise ValueError("unexpected write allocation")
    if b.memory:
        raise ValueError("premature RAM write")
    for i in range(4):
        if b.access("R", RAM+4*i) != (123+i, []):
            raise ValueError("write or read hit")
    if b.access("F", ROM) != (pattern(ROM), line("F", ROM)):
        raise ValueError("data line displaced I line")
    for beat in range(1, 5):
        _, bus = b.access("R", RAM+32, fail=beat)
        if bus != line("W", RAM)[:beat] or b.access("R", RAM) != (123, []):
            raise ValueError("lost dirty victim on write error")
    _, bus = b.access("R", RAM+32, fail=6)
    if bus != line("W", RAM) + line("R", RAM+32)[:2]:
        raise ValueError("wrong writeback/fill ordering")
    if b.memory != {RAM+4*i: 123+i for i in range(4)}:
        raise ValueError("wrong dirty data")
    if b.access("R", RAM) != (123, []):
        raise ValueError("old line lost after failed fill")
    if b.access("R", RAM+32)[1] != line("R", RAM+32):
        raise ValueError("clean line written back twice")
    if b.access("F", ROM) != (pattern(ROM), []):
        raise ValueError("D fill displaced I line")
    b.access("W", RAM+32, 42)
    b.access("R", RAM, reset=2)
    if b.access("R", RAM+32) != (42, line("R", RAM+32)):
        raise ValueError("committed words did not survive reset")
    return b.rows


def maintenance():
    cmd, a, z = 0x200c, RAM+0x40, RAM+0x200
    b = Bench(d_on=1, cache_dma=1)
    b.access("W", a, 55)
    b.access("W", z, 66)
    wb = line("W", z) + line("W", a)
    if b.access("W", cmd, 1, clean=1, fail=6)[1] != wb[:6]:
        raise ValueError("start visible despite failed clean")
    if b.access("W", cmd, 1, clean=1)[1] != wb[4:] + [("W", cmd)]:
        raise ValueError("premature start or redundant writeback")
    if b.memory[a] != 55 or b.memory[z] != 66:
        raise ValueError("source or destination was not written back")
    b.memory[z] = 77
    b.access("W", cmd, 2, invalidate=1, fail=1)
    if b.access("R", z) != (66, []):
        raise ValueError("failed handoff discarded line")
    b.access("W", cmd, 2, invalidate=1)
    if b.access("R", z) != (77, line("R", z)):
        raise ValueError("stale target")
    return b.rows


def bypass():
    b = Bench(d_on=1)
    for addr in (0x2000, 0x200c, RAM+0x40, RAM+0x13c, RAM+0x200, RAM+0x2fc, RAM+0x3f0):
        for i in (1, 2):
            b.memory[addr] = i
            if b.access("R", addr) != (i, [("R", addr)]):
                raise ValueError("cached volatile or shared data")
        if b.access("W", addr, 3)[1] != [("W", addr)] or b.memory[addr] != 3:
            raise ValueError("write bypass")
    return b.rows


def groups():
    return dict(instructions=instructions(), uncached=uncached(), writeback=writeback(),
                maintenance=maintenance(), bypass=bypass())
