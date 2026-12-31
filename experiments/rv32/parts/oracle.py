"""Independent RV32I field masks, immediate encoders and integer arithmetic."""

from itertools import product
from random import Random

from ..contract import WORDS

MASK = 0xffffffff
EDGES = (0, 1, MASK, 0x80000000, 0x7fffffff, 0x80818283, 0x01234567, 31, 32, 33)
# Instruction match/mask pairs. A kind of zero is reserved for an unsupported encoding.
# Order is the external 6-bit kind, starting at 1. This does not generate the DUT.
PATTERNS = (
    ("lui", 0x37, 0x7f), ("auipc", 0x17, 0x7f), ("jal", 0x6f, 0x7f),
    ("jalr", 0x67, 0x707f),
    *((name, value, 0x707f) for name, value in [
        ("beq", 0x0063), ("bne", 0x1063), ("blt", 0x4063), ("bge", 0x5063),
        ("bltu", 0x6063), ("bgeu", 0x7063), ("lb", 0x0003), ("lh", 0x1003),
        ("lw", 0x2003), ("lbu", 0x4003), ("lhu", 0x5003),
        ("sb", 0x0023), ("sh", 0x1023), ("sw", 0x2023),
        ("addi", 0x0013), ("slti", 0x2013), ("sltiu", 0x3013),
        ("xori", 0x4013), ("ori", 0x6013), ("andi", 0x7013)]),
    *((name, value, 0xfe00707f) for name, value in [
        ("slli", 0x1013), ("srli", 0x5013), ("srai", 0x40005013),
        ("add", 0x0033), ("sub", 0x40000033), ("sll", 0x1033), ("slt", 0x2033),
        ("sltu", 0x3033), ("xor", 0x4033), ("srl", 0x5033), ("sra", 0x40005033),
        ("or", 0x6033), ("and", 0x7033)]),
    ("fence", 0x0f, 0x707f), ("ecall", 0x73, MASK), ("ebreak", 0x100073, MASK),
)


def decode(word):
    hits = [k for k, (_, value, mask) in enumerate(PATTERNS, 1) if word & mask == value]
    if len(hits) > 1:
        raise ValueError(f"overlapping encodings: {hits}")
    return dict(kind=hits[0] if hits else 0, rd=word >> 7 & 31,
                rs1=word >> 15 & 31, rs2=word >> 20 & 31)


def decode_vectors():
    words = [*WORDS, 0, MASK]
    for _, value, mask in PATTERNS:
        words.extend((value, value | (MASK ^ mask)))
        words.extend(value ^ (1 << b) for b in range(32))
    # Cover every high/low function field combination for both arithmetic families.
    words.extend((hi << 25) | (lo << 12) | opcode
                 for hi, lo, opcode in product(range(128), range(8), (0x13, 0x33)))
    for word in dict.fromkeys(words):
        yield dict(insn=word), decode(word)


def imm_vectors():
    # Construct an instruction from a chosen signed displacement, not the reverse.
    # The S/B offsets and high bits of J are deliberately scattered.
    for name, bits, align in (("i", 12, 0), ("s", 12, 0), ("b", 13, 1),
                              ("u", 32, 12), ("j", 21, 1)):
        sign, unit = 1 << (bits-1), 1 << align
        for value in [-sign, -sign + unit, -unit, 0, unit, sign-unit,
                      *(1 << b for b in range(align, bits-1))]:
            v = value & ((1 << bits)-1)
            encoded, base = {
                "i": (v << 20, 0x000f8f93),
                "s": ((v >> 5 << 25) | ((v & 31) << 7), 0x01ffa023),
                "b": (((v >> 12) << 31) | (((v >> 5) & 63) << 25) |
                      (((v >> 1) & 15) << 8) | (((v >> 11) & 1) << 7), 0x01ff8063),
                "u": (v, 0xfb7),
                "j": (((v >> 20) << 31) | (((v >> 1) & 1023) << 21) |
                      (((v >> 11) & 1) << 20) | (v & 0xff000), 0xfef),
            }[name]
            yield dict(insn=encoded | base), dict(imm=value & MASK)
    # R0 disassembly, then JALR -1 and AUIPC with the high bit set.
    offsets = (0x80000000, 5, 0, 0, -1, -8, 256, 256, -14, 264, 0)
    for word, offset in zip(WORDS, offsets, strict=True):
        yield dict(insn=word), dict(imm=offset & MASK)
    yield dict(insn=0xfff100e7), dict(imm=MASK)
    yield dict(insn=0x80000017), dict(imm=0x80000000)
    for word in (0, 0xffffffff, 0x40005033):
        yield dict(insn=word), dict(imm=0)


def signed(x, width):
    return x - (1 << width) if x >= (1 << (width-1)) else x


def alu_vectors():
    rng = Random(32)
    pairs = [*product(EDGES, repeat=2),
             *((0x81234567, 0xffffffe0 | sh) for sh in range(32)),
             *((rng.getrandbits(32), rng.getrandbits(32)) for _ in range(128))]
    for a, b in pairs:
        amount = b % 32
        sa, sb = signed(a, 32), signed(b, 32)
        values = {0: a+b, 1: a << amount, 2: int(sa < sb), 3: int(a < b),
                  4: a ^ b, 5: a >> amount, 6: a | b, 7: a & b,
                  8: a-b, 13: sa >> amount}
        for op in range(16):
            yield dict(a=a, b=b, op=op), dict(y=values.get(op, 0) & MASK)


def lane_vectors():
    for offset, size, unsigned, word in product(range(4), range(4), (0, 1), EDGES):
        data = word ^ 0x12345678
        width = 1 << size
        ok = width <= 4 and offset % width == 0
        raw = word.to_bytes(4, "little")[offset:offset+width]
        value = int.from_bytes(raw, "little", signed=not unsigned)
        payload = data.to_bytes(4, "little")[:width]
        yield (dict(offset=offset, size=size, unsigned_load=unsigned, word=word, store_data=data),
               dict(aligned=int(ok), load=value & MASK if ok else 0,
                    byte_en=((1 << width)-1) << offset if ok else 0,
                    wdata=int.from_bytes(payload, "little") << (8*offset) if ok else 0))


# Seed one behavioral error per module without changing the testbench.
FAULTS = {
    "RegFile": ("bank[rs1]", "bank[(rs1 == 0) ? 1 : rs1]", "q1"),
    "Imm32": ("bit_at(insn, 7)", "bit_at(insn, 8)", "imm"),
    "Decode32": ("f7 == 32", "f7 == 33", "kind"),
    "Alu32": ("op == 13", "op == 14", "y"),
    "Lane32": ("shl(lanes, offset)", "shl(lanes, (offset == 3) ? 2 : offset)", "byte_en"),
}
