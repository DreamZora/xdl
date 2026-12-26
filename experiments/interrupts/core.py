"""Reactive M-only model at the master AXI pins, using the original RV32I ALU."""
from ..axi_lite import cpu
from ..machine.core import Processor as Machine, Trap
from ..rv32.contract import BASE, Commit
from ..rv32.core.oracle import retirement


class Processor(Machine):
    def _reset(self):
        self.boundary = None
        self.pending = 0
        super()._reset()
        self.state["mie"] = 0

    def arbitrate(self):
        if self.boundary is not None and self.state["mstatus"] & 8:
            ready = self.state["mie"] & self.pending
            for code in (11, 3, 7):
                if ready & (1 << code):
                    return 0x80000000 | code
        return 0

    def outputs(self):
        pins = super().outputs() | dict(mip=self.pending, interrupt=0)
        if self.arbitrate():
            pins.update(pc=self.boundary, trap=1, interrupt=1)
        if pins["csr_read"] and pins["insn"] >> 20 == 0x344 and pins["rd_we"]:
            pins["rd_data"] = self.pending
        return pins

    def _csr(self, insn, a):
        address = insn >> 20
        if address not in (0x304, 0x344):
            return super()._csr(insn, a)
        f3, source, rd = insn >> 12 & 7, insn >> 15 & 31, insn >> 7 & 31
        op = f3 & 3
        if not op:
            raise Trap(2, insn)
        value = self.pending if address == 0x344 else self.state["mie"]
        read = op != 1 or rd != 0
        write = op == 1 or source != 0
        change = {}
        if write and address == 0x304:
            mask = source if f3 & 4 else a
            change["mie"] = (mask if op == 1 else value | mask if op == 2 else value & ~mask) & 0x888
        return value, change, dict(csr_read=int(read), csr_write=int(write))

    def _transfer(self, op, addr, mask=15, data=0):
        if op == "R" and (addr & ~3) == self.clear + 0x74 and mask != 15:
            yield {}  # Issue, followed by a local error without any AXI request.
            yield {}
            return 2, 0
        return (yield from super()._transfer(op, addr, mask, data))

    def _enter(self, pc, cause, value):
        status = 0x1800 | ((self.state["mstatus"] & 8) << 4)
        self.state.update(mstatus=status, mepc=pc, mcause=cause, mtval=value)
        return self.state["mtvec"]

    def _run(self):
        regs = [0]*32
        pc, order = BASE, 0
        while True:
            # The local bridge has no other master. Its first idle cycle
            # accepts a fetch unless the CPU takes an interrupt instead.
            self.boundary = pc
            fetch = self._transfer("F", pc)
            yield next(fetch)
            cause = self.arbitrate()
            self.boundary = None
            if cause:
                pc = self._enter(pc, cause, 0)
                continue
            try:
                error, insn = yield from fetch
                if error:
                    insn = 0
                    raise Trap(1, pc)
                yield {}
                yield {}
                target, write, memory, changes, strobes = yield from self._execute(pc, insn, regs)
            except Trap as exc:
                yield dict(trap=1, pc=pc, insn=insn)
                pc = self._enter(pc, exc.cause, exc.value)
                continue
            record = retirement(Commit(order, pc, insn, target, write, memory))
            yield {key: record[key] for key in cpu.OUTPUTS if key in record} | strobes
            if write:
                regs[write[0]] = self.outputs()["rd_data"]
            self.state.update(changes)
            pc, order = target, order + 1
