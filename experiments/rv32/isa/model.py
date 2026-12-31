"""Architectural RV32I interpreter. No timing, Xumi or R1 decoder dependencies."""

from dataclasses import dataclass
from struct import unpack_from

from ..contract import BASE, SIZE, Commit

MASK = (1 << 32) - 1


@dataclass(frozen=True)
class Result:
    commits: list[Commit]
    names: list[str]
    final: bytes
    fault: int
    pc: int
    insn: int
    bad_addr: int | None = None
    bad_write: int | None = None


def signed(value, width=32):
    """Interpret a width-bit unsigned field as two's complement."""
    sign = 1 << (width - 1)
    return (value ^ sign) - sign


def alu(f3, f7, immediate, a, b):
    """Operands are 32-bit patterns, including sign-extended I immediates."""
    amount = b & 31
    if f7 == 32 and f3 == 5:
        return ("srai" if immediate else "sra"), signed(a) >> amount
    if not immediate and f7 == 32 and f3 == 0:
        return "sub", a - b
    if f7 and (not immediate or f3 in (1, 5)):
        return None
    names = (("addi", "slli", "slti", "sltiu", "xori", "srli", "ori", "andi")
             if immediate else ("add", "sll", "slt", "sltu", "xor", "srl", "or", "and"))
    results = (a + b, a << amount, int(signed(a) < signed(b)), int(a < b),
               a ^ b, a >> amount, a | b, a & b)
    return names[f3], results[f3]


def run(image: bytes, *, limit=2048, exit_addr=BASE + 0xF00) -> Result:
    """Stop on SW of 1 to exit_addr or the first exception, before trap entry.

    An unaligned transfer faults before a bus request. A transfer outside RAM
    faults at its response and retains the rejected address and active write data.
    """
    if len(image) > SIZE:
        raise ValueError("image exceeds 4 KiB of RAM")
    ram = bytearray(image.ljust(SIZE, b"\0"))
    regs = [0] * 32
    commits, names = [], []
    pc = BASE

    def stop(fault, bad_addr=None, bad_write=None):
        return Result(commits, names, bytes(ram), fault, pc, insn, bad_addr, bad_write)

    for order in range(limit):
        insn = 0
        if not BASE <= pc < BASE + SIZE:
            return stop(4)
        insn = unpack_from("<I", ram, pc - BASE)[0]
        op = insn & 127
        rd = insn >> 7 & 31
        f3, f7 = insn >> 12 & 7, insn >> 25
        a, b = regs[insn >> 15 & 31], regs[insn >> 20 & 31]
        imm = signed(insn >> 20, 12)
        next_pc = (pc + 4) & MASK
        value = memory = write = None

        if op == 0x37:
            name, value = "lui", insn & 0xFFFFF000
        elif op == 0x17:
            name, value = "auipc", pc + (insn & 0xFFFFF000)
        elif op == 0x6F:
            name, value = "jal", next_pc
            offset = ((insn >> 31) << 20 | (insn & 0xFF000) |
                      (insn >> 20 & 1) << 11 | (insn >> 21 & 1023) << 1)
            next_pc = (pc + signed(offset, 21)) & MASK
        elif op == 0x67 and f3 == 0:
            name, value = "jalr", next_pc
            next_pc = (a + imm) & 0xFFFFFFFE
        elif op == 0x63:
            if f3 in (2, 3):
                return stop(1)
            name = ("beq", "bne", "", "", "blt", "bge", "bltu", "bgeu")[f3]
            taken = (a == b, a != b, False, False, signed(a) < signed(b),
                     signed(a) >= signed(b), a < b, a >= b)[f3]
            if taken:
                offset = ((f7 >> 6) << 12 | (rd & 1) << 11 | (f7 & 63) << 5 | (rd & 30))
                next_pc = (pc + signed(offset, 13)) & MASK
        elif op in (0x03, 0x23):
            load = op == 0x03
            if f3 not in ((0, 1, 2, 4, 5) if load else (0, 1, 2)):
                return stop(1)
            name = ("lb", "lh", "lw", "", "lbu", "lhu")[f3] if load else ("sb", "sh", "sw")[f3]
            addr = (a + (imm if load else signed(f7 << 5 | rd, 12))) & MASK
            width = 1 << (f3 & 3)
            if addr % width:
                return stop(3)
            lane = addr % 4
            mask = ((1 << width) - 1) << lane
            payload = b & ((1 << (8 * width)) - 1)
            if not BASE <= addr < BASE + SIZE:
                return stop(5, addr, None if load else payload << (8 * lane))
            region = slice(addr - BASE, addr - BASE + width)
            if load:
                payload = int.from_bytes(ram[region], "little")
                value = signed(payload, 8 * width) if f3 < 4 else payload
            else:
                ram[region] = payload.to_bytes(width, "little")
            memory = ("R" if load else "W", addr, mask, payload << (8 * lane))
        elif op in (0x13, 0x33):
            result = alu(f3, f7, op == 0x13, a, imm & MASK if op == 0x13 else b)
            if result is None:
                return stop(1)
            name, value = result
        elif op == 0x0F and f3 == 0:
            # A single synchronous memory completes accesses in program order.
            name = "fence"
        elif insn == 0x00000073:
            return stop(6)
        elif insn == 0x00100073:
            return stop(7)
        else:
            return stop(1)

        if next_pc % 4:
            return stop(2)
        if value is not None and rd:
            regs[rd] = value & MASK
            write = (rd, regs[rd])
        commits.append(Commit(order, pc, insn, next_pc, write, memory))
        names.append(name)
        pc = next_pc
        if memory == ("W", exit_addr, 15, 1):
            return stop(0)
    raise ValueError(f"execution limit {limit} reached at pc={pc:#x}")
