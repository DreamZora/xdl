"""Reactive RV32I model for the M-only board, driven by accepted AXI replies.

Each yield is the state before one edge. A successful instruction changes
architectural state only after retirement. A synchronous exception discards
the instruction and updates the trap CSRs on a separate, non-retiring edge.
"""
from ..axi_lite import cpu
from ..mcu.core import Processor as BusProcessor
from ..rv32.contract import BASE, Commit
from ..rv32.core.oracle import retirement
from ..rv32.isa.model import MASK, alu, signed

CSRS = {0x300: "mstatus", 0x305: "mtvec", 0x340: "mscratch", 0x341: "mepc",
        0x342: "mcause", 0x343: "mtval"}
EXTRA = dict(trap=1, csr_read=1, csr_write=1) | dict.fromkeys(CSRS.values(), 32)
IDLE = cpu.IDLE | dict.fromkeys(EXTRA, 0)


class Trap(Exception):
    def __init__(self, cause, value):
        self.cause = cause
        self.value = value


class Processor(BusProcessor):
    def _reset(self):
        self.state = dict.fromkeys(CSRS.values(), 0) | dict(mstatus=0x1800, mtvec=BASE)
        super()._reset()

    def outputs(self):
        return IDLE | self.state | self._pins

    def _csr(self, insn, a):
        number = insn >> 20
        f3, rs1, rd = insn >> 12 & 7, insn >> 15 & 31, insn >> 7 & 31
        op = f3 & 3
        # The encoded register number controls suppression, even if x[rs1] is zero.
        read = op != 1 or rd != 0
        write = op == 1 or rs1 != 0
        if not op or not (number in CSRS or (number == 0xF14 and not write)):
            raise Trap(2, insn)
        old = self.state[CSRS[number]] if number in CSRS else 0
        updates = {}
        if write:
            operand = rs1 if f3 & 4 else a
            new = {1: operand, 2: old | operand, 3: old & ~operand}[op]
            if number == 0x300:
                new = 0x1800 | (new & 0x88)
            elif number in (0x305, 0x341):
                new &= ~3
            updates[CSRS[number]] = new
        return old, updates, dict(csr_read=int(read), csr_write=int(write))

    def _memory(self, load, addr, f3, b):
        width = 1 << (f3 & 3)
        if addr % width:
            raise Trap(4 if load else 6, addr)
        lane = addr % 4
        mask = ((1 << width) - 1) << lane
        bits = width * 8
        active = (1 << bits) - 1
        data = (b & active) << (8 * lane)
        op = "R" if load else "W"
        error, word = yield from self._transfer(op, addr, mask, data)
        if error:
            raise Trap(5 if load else 7, addr)
        value = None
        if load:
            payload = word >> (8 * lane) & active
            value = signed(payload, bits) if f3 < 4 else payload
            data = payload << (8 * lane)
        return value, (op, addr, mask, data)

    def _execute(self, pc, insn, regs):
        op, rd = insn & 127, insn >> 7 & 31
        f3, f7 = insn >> 12 & 7, insn >> 25
        a, b = regs[insn >> 15 & 31], regs[insn >> 20 & 31]
        imm = signed(insn >> 20, 12)
        target = (pc + 4) & MASK
        value = memory = None
        updates, strobes = {}, {}

        if op == 0x37:
            value = insn & 0xFFFFF000
        elif op == 0x17:
            value = pc + (insn & 0xFFFFF000)
        elif op in (0x13, 0x33):
            result = alu(f3, f7, op == 0x13, a, imm & MASK if op == 0x13 else b)
            if result is None:
                raise Trap(2, insn)
            value = result[1]
        elif op == 0x63 and f3 not in (2, 3):
            take = (a == b, a != b, False, False, signed(a) < signed(b),
                    signed(a) >= signed(b), a < b, a >= b)[f3]
            if take:
                offset = ((f7 >> 6) << 12 | (rd & 1) << 11 | (f7 & 63) << 5 | (rd & 30))
                target = (pc + signed(offset, 13)) & MASK
        elif op == 0x6F:
            offset = ((insn >> 31) << 20 | (insn & 0xFF000) |
                      (insn >> 20 & 1) << 11 | (insn >> 21 & 1023) << 1)
            value, target = target, (pc + signed(offset, 21)) & MASK
        elif op == 0x67 and f3 == 0:
            value, target = target, (a + imm) & 0xFFFFFFFE
        elif op in (0x03, 0x23):
            load = op == 0x03
            if f3 not in ((0, 1, 2, 4, 5) if load else (0, 1, 2)):
                raise Trap(2, insn)
            addr = (a + (imm if load else signed(f7 << 5 | rd, 12))) & MASK
            value, memory = yield from self._memory(load, addr, f3, b)
        elif op == 0x0F and f3 == 0:
            pass  # FENCE, with no buffered transfers.
        elif insn == 0x00000073:
            raise Trap(11, 0)
        elif insn == 0x00100073:
            raise Trap(3, pc)
        elif insn == 0x30200073:
            target = self.state["mepc"]
            updates["mstatus"] = 0x1880 | ((self.state["mstatus"] & 0x80) >> 4)
        elif op == 0x73:
            value, updates, strobes = self._csr(insn, a)
        else:
            raise Trap(2, insn)

        if target % 4:
            raise Trap(0, target)
        write = (rd, value & MASK) if rd and value is not None else None
        return target, write, memory, updates, strobes

    def _run(self):
        regs = [0] * 32
        pc, order = BASE, 0
        while True:
            try:
                error, insn = yield from self._transfer("F", pc)
                if error:
                    insn = 0
                    raise Trap(1, pc)
                yield {}  # Decode
                yield {}  # Execute
                result = yield from self._execute(pc, insn, regs)
            except Trap as trap:
                yield dict(trap=1, pc=pc, insn=insn)
                status = 0x1800 | ((self.state["mstatus"] & 8) << 4)
                self.state.update(mstatus=status, mepc=pc, mcause=trap.cause, mtval=trap.value)
                pc = self.state["mtvec"]
                continue

            target, write, memory, updates, strobes = result
            record = retirement(Commit(order, pc, insn, target, write, memory))
            yield {pin: record[pin] for pin in cpu.OUTPUTS if pin in record} | strobes
            if write:
                regs[write[0]] = write[1]
            self.state.update(updates)
            pc, order = target, order + 1
