"""Seeded RV32I differential programs. Every path is finite and initialized."""

from random import Random

SEEDS = (32, 2026, 65537)
REG_OPS = ("add", "sub", "xor", "or", "and", "slt", "sltu", "sll", "srl", "sra")
IMM_OPS = ("addi", "slti", "sltiu", "xori", "ori", "andi")
SHIFTS = ("slli", "srli", "srai")
BRANCHES = ("beq", "bne", "blt", "bge", "bltu", "bgeu")
WIDTHS = {"lb": 1, "lbu": 1, "lh": 2, "lhu": 2, "lw": 4, "sb": 1, "sh": 2, "sw": 4}


def source(seed: int) -> str:
    rng = Random(seed)
    # Only scratch or x0 can be destinations after initialization. Keep the
    # addresses and extreme shift counts intact throughout the random stream.
    scratch = [f"x{i}" for i in (1, 2, 3, 4, 5, 6, 20, 21, 22, 23)]
    sources = [*scratch, "x0", "x25", "x26", "x27", "x28", "x29"]
    lines = [
        ".option norvc", ".option norelax", ".section .text", ".globl _start", "_start:",
        "    lui x31, 0x80001", "    addi x30, x31, -2048",  # data at 0x80000800
        "    lui x29, 0x80000", "    addi x28, x29, -1",
        "    addi x27, x0, 32", "    addi x26, x0, -1", "    addi x25, x0, 33",
    ]
    for reg in scratch:
        lines.append(f"    addi {reg}, x0, {rng.randrange(-2048, 2048)}")
    lines.extend([
        "    add x1, x29, x29", "    sub x1, x1, x26", "    addi x2, x28, 1",
        "    sra x3, x2, x26", "    srl x4, x2, x27", "    sll x5, x28, x25",
        "    srai x5, x5, 31", "    srli x6, x2, 0", "    add x0, x6, x5",
        "    sb x26, 3(x30)", "    lb x0, 3(x30)", "    lbu x21, 3(x30)",
    ])

    # Exercise each family twice. Each branch can skip only its own XOR,
    # so a data-dependent outcome cannot skip a required initializer or exit.
    ops = [*REG_OPS, *IMM_OPS, *SHIFTS, *WIDTHS, *BRANCHES]
    for group in range(2):
        rng.shuffle(ops)
        for op in ops:
            a, b = rng.choice(sources), rng.choice(sources)
            dest = rng.choice((*scratch, "x0"))
            if op in REG_OPS:
                lines.append(f"    {op} {dest}, {a}, {b}")
            elif op in IMM_OPS:
                imm = rng.choice((-2048, -1, 0, 1, 2047, rng.randrange(-2048, 2048)))
                lines.append(f"    {op} {dest}, {a}, {imm}")
            elif op in SHIFTS:
                amount = rng.choice((0, 1, 31, rng.randrange(32)))
                lines.append(f"    {op} {dest}, {a}, {amount}")
            elif op in WIDTHS:
                offset = rng.randrange(0, 64, WIDTHS[op])
                reg = a if op.startswith("s") else dest
                lines.append(f"    {op} {reg}, {offset}(x30)")
            else:
                label = f".L{op}_{group}"
                lines.extend([f"    {op} {a}, {b}, {label}",
                              f"    xor {dest}, {a}, {b}", label + ":"])

    lines.extend([
        "    addi x1, x0, 1", "    sw x1, -256(x31)", ".globl stop", "stop:",
        "    jal x0, stop", ".section .data",
    ])
    lines.extend(f"    .word 0x{rng.getrandbits(32):08x}" for _ in range(16))
    return "\n".join(lines) + "\n"
