"""Independent case inputs and one edited next assignment in each project."""
from dataclasses import dataclass
from types import SimpleNamespace

from ...baselines import fixed
from ...interrupts import controller
from ...machine.csr import encode
from ...mcu import uart, watchdog
from . import Write, lower, merge


def csr_suite():
    """Literal expected read/write/commit events for selected IrqCsr instructions."""
    rows = []
    state = dict.fromkeys(CSR.OUTPUTS, 0) | dict(mstatus=0x1800, mtvec=0x80000000)

    def tick(insn, legal, read, write, old, *, data=0, commit=1, meip=0, mie=None):
        pins = dict.fromkeys(CSR.INPUTS, 0) | dict(rst=int(not rows), insn=insn, src=data,
                                                   commit=commit, meip=meip)
        before = state | dict(csr_op=int(bool(insn)), legal=legal, csr_read=read,
                              csr_write=write, old_value=old, mip=meip << 11)
        if mie is not None:
            state["mie"] = mie
        after = before | dict(mie=state["mie"], old_value=state["mie"] if mie is not None else old)
        rows.append((pins, after, before))

    tick(0, 0, 0, 0, 0)
    tick(encode(0xf14, 2, 0, 1), 1, 1, 0, 0)  # read-only
    tick(encode(0xf14, 2, 3, 1), 0, 0, 0, 0)  # x3 holds zero
    tick(encode(0x344, 1, 0, 1), 1, 1, 1, 0x800, meip=1)  # accepted but ignored
    set_all = encode(0x304, 1, 3, 1)
    tick(set_all, 1, 0, 0, 0, data=0xffffffff, commit=0)
    tick(set_all, 1, 1, 1, 0, data=0xffffffff, mie=0x888)
    tick(encode(0x304, 3, 3, 1), 1, 1, 1, 0x888, data=128, mie=0x808)
    tick(encode(0x304, 2, 0, 1), 1, 1, 0, 0x808)
    return rows, {}


CSR = SimpleNamespace(
    GRAPH={"IrqCsr": {}}, suite=csr_suite,
    INPUTS=dict(rst=1, insn=32, src=32, commit=1, exception=1, boundary=1, msip=1,
                mtip=1, meip=1, trap_pc=32, trap_cause=32, trap_value=32),
    OUTPUTS=dict(csr_op=1, legal=1, is_mret=1, old_value=32, csr_read=1, csr_write=1,
                 mstatus=32, mtvec=32, mscratch=32, mepc=32, mcause=32, mtval=32, mie=32,
                 mip=32, interrupt=1))


@dataclass(frozen=True)
class Trial:
    unit: object
    original: str
    width: int
    writes: tuple[Write, ...]

    @property
    def top(self):
        return next(iter(self.unit.GRAPH))

    @property
    def register(self):
        return self.original.split()[1]

    def candidate(self):
        return lower(self.register, self.width, *self.writes)

    def library(self):
        """Sequence a library call per update, without rank metadata."""
        old = self.register
        first, *tail = self.writes
        expr = merge(self.width, old, first.guard, first.mask, first.value)
        if not tail:
            return f"next {old} = {expr}"
        second, = tail
        temp = old + "_step1"
        second_expr = merge(self.width, temp, second.guard, second.mask, second.value)
        return f"let {temp} = {expr}\n        next {old} = {second_expr}"


TRIALS = (
    Trial(CSR, "next enables = (update & enable_sel) ? (data & 2184) : enables", 32,
          (Write(1, "update & enable_sel", 0x888, "data"),)),
    Trial(controller, "next latched = rises | (claim ? (latched & (winner ^ 4294967295)) : latched)",
          32, (Write(1, "claim", "winner", "zeros"), Write(2, None, "rises", "rises"))),
    Trial(watchdog, "next cause = expire | (cause & !clear)", 1,
          (Write(1, "clear", 1, "0"), Write(2, "expire", 1, "1"))),
    Trial(uart, "next valid = full | complete", 1,
          (Write(1, "consume", 1, "0"), Write(2, "complete", 1, "1"))),
    Trial(fixed, "next wide = move1 ? total : wide", 17,
          (Write(1, "move1", 0x7f, "total"), Write(2, "move1", 0x1ff80, "total"))),
)
