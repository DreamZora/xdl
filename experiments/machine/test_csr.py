"""Architectural landmarks independent of the CSR leaf's generated trace."""
import unittest

from .csr import IDLE, MRET, RESET, Model, encode, suite, sweep


class MachineCsrTests(unittest.TestCase):
    def setUp(self):
        self.model = Model()

    def issue(self, word, value=0, **changes):
        pins = dict(IDLE, insn=word, src=value, commit=1) | changes
        _, new, old = self.model.step(pins)
        return old, new

    def test_register_and_immediate_forms_return_old_value(self):
        # Each row fixes the expected value after one instruction. The number
        # in the immediate field must win even if the src bus is nonzero.
        value = 0
        for op, source, data, result in ((1, 3, 0x80000030, 0x80000030),
                                         (2, 5, 0x40000007, 0xc0000037),
                                         (3, 9, 0x80000004, 0x40000033),
                                         (5, 29, 0xffffffff, 29),
                                         (6, 2, 0xdeadbeef, 31),
                                         (7, 10, 0x80000000, 21)):
            old, new = self.issue(encode(0x340, op, source, 9), data)
            self.assertEqual((old["old_value"], old["csr_read"], old["csr_write"]), (value, 1, 1))
            self.assertEqual(new["mscratch"], result)
            value = result

    def test_suppression_checks_encoded_x0_and_read_only_permission(self):
        for op in (1, 5):
            old, _ = self.issue(encode(0x340, op, 0, 0), 0xfeed)
            self.assertEqual((old["csr_read"], old["csr_write"]), (0, 1))
            self.assertEqual(self.model.regs["mscratch"], 0)
            old, _ = self.issue(encode(0xf14, op, 0, 4))
            self.assertEqual((old["legal"], old["csr_read"], old["csr_write"]), (0, 0, 0))
        for op in (2, 3, 6, 7):
            old, _ = self.issue(encode(0xf14, op, 0, 0))
            self.assertEqual((old["legal"], old["csr_read"], old["csr_write"]), (1, 1, 0))
            # CSRRS/CSRRC with x1 holding zero still attempt a write.
            old, _ = self.issue(encode(0xf14, op, 1, 6), 0)
            self.assertEqual((old["legal"], old["csr_read"], old["csr_write"]), (0, 0, 0))
            old, _ = self.issue(encode(0x340, op, 1, 6), 0)
            self.assertEqual((old["legal"], old["csr_read"], old["csr_write"]), (1, 1, 1))

    def test_masked_fields_and_reserved_addresses(self):
        for index in (0x300, 0x305, 0x340, 0x341, 0x342, 0x343):
            self.issue(encode(index, 1, 31, 31), 0xffffffff)
        frozen = dict(mstatus=0x1888, mtvec=0xfffffffc, mscratch=0xffffffff,
                      mepc=0xfffffffc, mcause=0xffffffff, mtval=0xffffffff)
        for index in (0x000, 0x100, 0x301, 0x304, 0x344, 0x7c0, 0xc00, 0xfff):
            old, _ = self.issue(encode(index, 2, 0, 1))
            self.assertEqual((old["csr_op"], old["legal"], old["csr_read"]), (1, 0, 0))
            self.assertEqual(self.model.regs, frozen)
        for word in (0x00000073, 0x00100073, 0x302000f3, 0x30208073, 0x30204073):
            old, _ = self.issue(word)
            self.assertEqual((old["is_mret"], old["csr_op"]), (0, 0))
            self.assertEqual(self.model.regs, frozen)

    def test_precise_priority_when_events_collide(self):
        trap = dict(enter=1, trap_pc=0x800003ff, trap_cause=5, trap_value=0x1004)
        self.issue(encode(0x300, 5, 8, 0))
        self.issue(encode(0x305, 1, 2, 3), 0x80000103)
        old, _ = self.issue(encode(0x340, 1, 1, 1), 0x42, **trap)
        self.assertEqual((old["csr_read"], old["csr_write"]), (0, 0))
        self.assertEqual(self.model.regs, dict(mstatus=0x1880, mtvec=0x80000100, mscratch=0,
                                                mepc=0x800003fc, mcause=5, mtval=0x1004))
        self.assertEqual(self.issue(MRET, commit=0)[1]["mstatus"], 0x1880)
        self.assertEqual(self.issue(MRET)[1]["mstatus"], 0x1888)
        self.assertEqual(self.issue(MRET, **trap)[1]["mstatus"], 0x1880)
        self.assertEqual(self.issue(MRET, **trap)[1]["mstatus"], 0x1800)
        self.assertEqual(self.issue(MRET)[1]["mstatus"], 0x1880)
        self.issue(encode(0x341, 1, 5, 2), 0xff, rst=1, **trap)
        self.assertEqual(self.model.regs, RESET)

    def test_replay_coverage(self):
        rows, report = suite()
        self.assertEqual(len(rows), 422)
        self.assertEqual(report, dict(reads=188, writes=170, illegal=173, entries=10, returns=2))
        for pins, new, old in rows:
            if not pins["commit"] or pins["enter"] or not old["legal"]:
                self.assertEqual((old["csr_read"], old["csr_write"]), (0, 0))
            if pins["rst"]:
                self.assertEqual({k: new[k] for k in RESET}, RESET)

    def test_every_csr_number(self):
        rows = sweep()
        self.assertEqual(len(rows), 8193)
        for i in range(4096):
            write, read = rows[1+2*i:3+2*i]
            rw = i in (0x300, 0x305, 0x340, 0x341, 0x342, 0x343)
            self.assertEqual((write[2]["legal"], read[2]["legal"]), (rw, rw or i == 0xf14))
            self.assertFalse(read[2]["csr_write"])
