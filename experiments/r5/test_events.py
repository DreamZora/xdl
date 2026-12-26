"""Comparison probes use the reviewed rows, without invoking a compiler."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage8b.system import prepare
from . import compare, native


class Events(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as tmp:
            case = prepare(Path(tmp), "r6a2", "irq")
        cls.rows, cls.samples = case.rows, case.samples
        cls.reference = native(case.rows, case.samples)

    def changed(self, field, *, xor=1, when=None):
        rows = self.rows.copy()
        index = next(i for i, (_, _, pre) in enumerate(rows) if pre and pre[when or field])
        pins, post, pre = rows[index]
        rows[index] = pins, post, pre | {field: pre[field] ^ xor}
        return native(rows, self.samples)

    def test_extend_wait_after_first_accepted_read(self):
        # Between the first AR and its response the master is waiting, no
        # payload is transferred, and no serial frame has started.
        self.assertTrue(self.rows[2][2]["m0_arvalid"] and self.rows[2][2]["m0_arready"])
        self.assertTrue(self.rows[3][2]["m0_rready"] and not self.rows[3][2]["m0_rvalid"])
        rows = self.rows[:4] + [self.rows[3]] * 7 + self.rows[4:]
        later = native(rows, self.samples+7)
        self.assertEqual(later.events[0].sample, self.reference.events[0].sample+7)
        compare(self.reference, later)

    def test_address_data_and_mask_are_observable(self):
        for signal, valid, change in (("m0_araddr", "m0_arvalid", 4),
                                      ("m0_rdata", "m0_rvalid", 1),
                                      ("m0_wstrb", "m0_wvalid", 2),
                                      ("s1_wstrb", "s1_wvalid", 4)):
            with self.subTest(signal=signal), self.assertRaisesRegex(ValueError, "event .*sample="):
                compare(self.reference, self.changed(signal, xor=change, when=valid))

    def test_repeated_claim_has_identical_final_ram(self):
        n = next(i for i, (_, _, pre) in enumerate(self.rows)
                 if pre and pre["penable"] and pre["pready"] and pre["paddr"] == 0x1078)
        repeated = self.rows[:n] + [self.rows[n]] + self.rows[n:]
        extra = native(repeated, self.samples+1)
        self.assertEqual(self.reference.ram, extra.ram)
        with self.assertRaisesRegex(ValueError, "event .*apb"):
            compare(self.reference, extra)

    def test_missing_commit_or_changed_interrupt(self):
        with self.assertRaisesRegex(ValueError, "event .*commit"):
            compare(self.reference, self.changed("retire"))
        with self.assertRaisesRegex(ValueError, "event .*interrupt"):
            compare(self.reference, self.changed("pc", when="interrupt", xor=4))

    def test_reject_second_master_even_while_stalled(self):
        rows = self.rows.copy()
        pins, post, pre = rows[4]
        rows[4] = dict(pins, m1_arvalid=1), post, dict(pre, m1_arready=0)
        with self.assertRaisesRegex(ValueError, "sample 5: second master"):
            native(rows, self.samples)
