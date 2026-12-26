"""Guard against mixing program order, retirement order and global samples."""
import unittest

from ..contract import BASE
from ..core.oracle import vectors
from ..core.replay import locate
from .__main__ import context
from .cases import stops
from .writeback import consumed


class ReplayTests(unittest.TestCase):
    def test_boundary_and_context(self):
        first, second = list(stops())[:2]
        plans = [(case, *vectors(case, {})) for case in (first, second)]
        end = len(plans[0][1])
        self.assertEqual(locate(plans, end), (first, 0))
        self.assertEqual(locate(plans, end+1), (second, 0))
        self.assertEqual(locate(plans, end+len(plans[1][1])), (second, 1))
        docs = {second.name: ("digest", {BASE: "addi x2, x0, -1"})}
        self.assertEqual(context(second, 0, docs)["assembly"], "addi x2, x0, -1")
        self.assertEqual(context(second, 1, docs)["fault"], 7)
        for invalid in (0, end+len(plans[1][1])+1):
            with self.assertRaisesRegex(ValueError, "outside"):
                locate(plans, invalid)

    def test_consumption_requires_a_live_register(self):
        def row(insn, rd, rst=0):
            return dict(inputs=dict(rst=rst), expect=dict(insn=insn, rd_we=int(rd != 0),
                                                         rd=rd, retire=1))

        lui = row(0x800000B7, 1)
        use = row(0x00108113, 2)  # addi x2, x1, 1
        overwrite = row(0x00100093, 1)  # addi x1, x0, 1
        self.assertTrue(consumed([lui, use], 2, 1))
        # An overlapping immediate field in LUI is not a register read.
        self.assertFalse(consumed([lui, row(0x00008137, 2)], 2, 1))
        self.assertFalse(consumed([lui, overwrite, use], 3, 1))
        self.assertFalse(consumed([lui, row(0, 0, rst=1), use], 3, 1))
