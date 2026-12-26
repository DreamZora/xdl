"""Instruction words checked with llvm-mc --triple=riscv32 -show-encoding."""

from struct import pack
import unittest

from .. import contract
from ..contract import BASE, SIZE
from ..core import variants
from .model import run

END = BASE + SIZE
ECALL = 0x00000073
EBREAK = 0x00100073
X1_BASE = 0x800000B7
X31_END = 0x80001FB7
X30_MINUS_128 = 0xF8000F13


def words(*program):
    return pack(f"<{len(program)}I", *program)


class ModelTests(unittest.TestCase):
    def test_audited_programs(self):
        for image, expected, final in ((contract.INITIAL, contract.expected(), contract.FINAL),
                                       (variants.IMAGE, variants.expected(), variants.FINAL)):
            r = run(image, exit_addr=contract.EXIT, limit=len(expected))
            self.assertEqual((r.fault, r.pc), (0, expected[-1].next_pc))
            self.assertEqual(r.commits, expected)
            self.assertEqual(r.final, final)

    def test_exit_requires_word_store(self):
        r = run(words(0x800010B7, 0x00100113, 0xF0208023, 0xF020A023, EBREAK))
        self.assertEqual(r.names, ["lui", "addi", "sb", "sw"])
        self.assertEqual((r.fault, r.pc), (0, BASE + 16))

    def test_narrow_lanes_and_sign_extension(self):
        r = run(words(X31_END, X30_MINUS_128, 0xFFEF8FA3, 0xFFFF8083, 0xFFFFC103,
                      0x001F0F13, 0xFFEF9F23, 0xFFEF9183, 0xFFEFD203, 0xFFCFA283, EBREAK))
        self.assertEqual(r.names, "lui addi sb lb lbu addi sh lh lhu lw".split())
        self.assertEqual((r.fault, r.pc, r.insn), (7, BASE + 40, EBREAK))
        self.assertEqual([c.write for c in r.commits[2:]], [
            None, (1, 0xFFFFFF80), (2, 128), (30, 0xFFFFFF81),
            None, (3, 0xFFFFFF81), (4, 0xFF81), (5, 0xFF810000),
        ])
        self.assertEqual([c.memory for c in r.commits if c.memory], [
            *((op, END-1, 8, 0x80000000) for op in "WRR"),
            *((op, END-2, 12, 0xFF810000) for op in "WRR"),
            ("R", END-4, 15, 0xFF810000),
        ])
        self.assertEqual(r.final[-4:], bytes.fromhex("00 00 81 ff"))

    def test_misalignment_precedes_access(self):
        for insn in (0xFFFF9003, 0xFFEFA003, 0xFFEF9EA3, 0xFFEFAF23):
            image = words(X31_END, X30_MINUS_128, insn)
            r = run(image)
            self.assertEqual((r.fault, r.pc, r.insn), (3, BASE + 8, insn))
            self.assertEqual((r.bad_addr, r.bad_write), (None, None))
            self.assertEqual(r.names, ["lui", "addi"])
            self.assertEqual(r.final, image.ljust(SIZE, b"\0"))

    def test_outside_ram_including_load_to_x0(self):
        for insn, lane, data in ((0x000F8003, 0, None), (0x01EF81A3, 3, 0x80000000),
                                 (0x01EF9123, 2, 0xFF800000)):
            r = run(words(X31_END, X30_MINUS_128, insn))
            self.assertEqual((r.fault, r.pc, r.insn), (5, BASE + 8, insn))
            self.assertEqual((r.bad_addr, r.bad_write), (END + lane, data))
            self.assertEqual(len(r.commits), 2)

    def test_signedness_shift_amount_and_pc_wrap(self):
        r = run(words(X1_BASE, 0xFFF00113, 0x002111B3, 0x4020D233, 0x0020D2B3,
                      0x0020A333, 0x001133B3, 0xFFF0B413, 0x8000A493, 0x80000517, ECALL))
        self.assertEqual((r.fault, r.pc, r.insn), (6, BASE + 40, ECALL))
        self.assertEqual(r.names, "lui addi sll sra srl slt sltu sltiu slti auipc".split())
        values = [BASE, 0xFFFFFFFF, BASE, 0xFFFFFFFF, 1, 1, 0, 1, 1, 36]
        self.assertEqual([c.write for c in r.commits], list(enumerate(values, 1)))

    def test_jalr_reads_old_rs1_and_clears_bit_zero(self):
        r = run(words(X1_BASE, 0x00D080E7, ECALL, EBREAK))  # jalr x1,13(x1)
        self.assertEqual((r.fault, r.pc), (7, BASE + 12))
        self.assertEqual(r.commits[1].write, (1, BASE + 8))

    def test_alignment_only_for_taken_targets(self):
        for insn in (0x002000EF, 0x00F080E7, 0x00009163):  # jal, jalr, bne
            r = run(words(X1_BASE, insn))
            self.assertEqual((r.fault, r.pc, r.names), (2, BASE + 4, ["lui"]))
        r = run(words(X1_BASE, 0x00008163, ECALL))  # beq x1,x0,+2 falls through
        self.assertEqual((r.fault, r.pc), (6, BASE + 8))

    def test_out_of_range_aligned_jump_retires_first(self):
        for insn, delta in ((0x800000EF, -1048576), (0x8000C063, -4096)):
            r = run(words(X1_BASE, insn))
            self.assertEqual((r.fault, r.pc, r.insn), (4, BASE + 4 + delta, 0))
            self.assertEqual(r.commits[1].next_pc, r.pc)

    def test_fence_and_illegal_encodings(self):
        # FENCE ignores fm, pred, succ, rs1 and rd. Reject FENCE.I, M, CSR,
        # reserved branch, shift, JALR, load and store encodings.
        for insn in (0x100F, 0x02000033, 0x1073, 0x2073, 0x2063, 0x02001013,
                     0x60005013, 0x1067, 0x3003, 0x6023, 0xFFFFFFFF):
            r = run(words(0xFFFF8F8F, insn))
            self.assertEqual((r.fault, r.pc, r.insn), (1, BASE + 4, insn))
            self.assertEqual(r.names, ["fence"])
            self.assertIsNone(r.commits[0].write)

    def test_bounds(self):
        with self.assertRaisesRegex(ValueError, "limit 7"):
            run(words(0x6F), limit=7)  # jal x0,0
        with self.assertRaisesRegex(ValueError, "4 KiB"):
            run(bytes(SIZE + 1))
