"""Synthetic independently driven memory with injected failures and cancellations."""
from . import INPUTS, ROM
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

    def access(self, op, addr, value=0, *, fail=0, reset=0):
        row = self.tick(req_valid=1, addr=addr, req_data=value, write_en=int(op == "W"),
                        fetch=int(op == "F"))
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


def groups():
    return dict(instructions=instructions(), uncached=uncached())
