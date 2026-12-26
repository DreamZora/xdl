"""Program invariants and independently specified synchronous stop boundaries."""

from struct import pack, unpack_from

from ..contract import BASE, SIZE
from ..core.oracle import Case, SEED, request
from .build import ALLOWED
from .model import run

# Prefix, offending word, expected stop code. A rejected instruction never
# retires, and the word following it must have no effect.
LUI = 0x800000B7  # x1 = BASE
END = 0x800010B7  # x1 = BASE + SIZE
ADDI = 0xFFF00113  # x2 = -1
STOPS = {
    "ecall": ((), 0x00000073, 6),
    "ebreak": ((ADDI,), 0x00100073, 7),
    "fence_fields": ((0xFFFF8F8F, 0x8330000F), 0x00100073, 7),
    "fence_i": ((), 0x0000100F, 1),
    "csr": ((), 0x00101073, 1),
    "mul": ((), 0x02000033, 1),
    "compressed": ((), 0x00000001, 1),
    "bad_slli": ((ADDI,), 0x02011093, 1),
    "bad_srli": ((ADDI,), 0x60015093, 1),
    "bad_branch": ((), 0x00002063, 1),
    "bad_jalr": ((), 0x00001067, 1),
    "bad_store": ((LUI,), 0x0000B023, 1),
    "bad_load": ((LUI,), 0x0000B003, 1),
    "jal_align": ((), 0x002000EF, 2),  # jal x1,+2
    "jalr_align": ((LUI,), 0x00F080E7, 2),  # clear bit 0, bit 1 still set
    "taken_align": ((), 0x00000163, 2),  # beq x0,x0,+2
    "not_taken": ((LUI, 0x00008163), 0x00000073, 6),
    "lh_align": ((LUI,), 0x00109003, 3),  # lh x0,1(x1)
    "sh_align": ((LUI, ADDI), 0x002090A3, 3),
    "lw_align": ((LUI,), 0x0020A003, 3),
    "sw_align": ((LUI, ADDI), 0x0020A123, 3),
    "fetch_end": ((END, 0x000080E7), 0, 4),  # jalr retires before failed fetch
    "lb_x0_error": ((END,), 0x00308003, 5),
    "sb_error": ((END, ADDI), 0x002081A3, 5),
    "sh_error": ((END, ADDI), 0x00209123, 5),
    "sw_error": ((END, ADDI), 0x0020A023, 5),
}


def stops():
    for name, (prefix, insn, fault) in STOPS.items():
        image = pack(f"<{len(prefix)+2}I", *prefix, insn, ADDI).ljust(SIZE, b"\0")
        result = run(image, limit=len(prefix)+1)
        pc = BASE + (SIZE if fault == 4 else 4*len(prefix))
        if ((result.pc, result.insn, result.fault, len(result.commits)) !=
                (pc, insn, fault, len(prefix)) or result.final != image):
            raise ValueError(f"{name}: wrong exception or side effect")
        rejected = None
        if fault == 5:
            addr = result.bad_addr
            width = 1 << ((insn >> 12) & 3)
            mask = ((1 << width)-1) << (addr % 4)
            rejected = request(addr, write=int(result.bad_write is not None),
                               value=result.bad_write or 0, mask=mask)
        yield Case(name, image, image, result.commits, seed=SEED, fault=fault,
                   failed_request=rejected)


def kernel_signature():
    state = 0x13579BDF
    for sample in (-128, 127, 0, -1, 1, 42):
        state = (((state << 5) | (state >> 27)) + sample) & 0xFFFFFFFF
    return state


def validate(name, result):
    if result.fault or not result.commits or result.commits[-1].memory != ("W", BASE+0xF00, 15, 1):
        raise ValueError(f"{name}: expected exit, fault {result.fault} at {result.pc:#x}")
    if name == "coverage":
        if set(result.names) != ALLOWED:
            raise ValueError(f"unexpected coverage: {set(result.names) ^ ALLOWED}")
        if unpack_from("<II", result.final, 0x800) != (0xFF80A57F, 0x55AA55AA):
            raise ValueError("incorrect lanes or store from a skipped branch")
        for op in ("beq", "bne", "blt", "bge", "bltu", "bgeu"):
            paths = {c.next_pc != c.pc+4 for c, kind in zip(result.commits, result.names)
                     if kind == op}
            if paths != {True, False}:
                raise ValueError(f"missing branch direction for {op}")
    signature = {"coverage": 0xFF80A57F, "kernel": kernel_signature()}.get(name)
    if signature is not None and unpack_from("<I", result.final, 0xE00)[0] != signature:
        raise ValueError(f"{name}: wrong signature")
    return signature


def firmware(name, image, result):
    for seed in (0, SEED):
        yield Case(name + ("_wait" if seed else ""), image, result.final,
                   result.commits, seed=seed, max_samples=8192)
