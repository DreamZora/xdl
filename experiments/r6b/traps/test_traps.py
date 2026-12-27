"""No compiler needed. Compare both sides of every edge to the separate ISA model."""
import unittest

from ..model import Core
from . import NEXT, PC, WRONG, plan


class TrapSchedule(unittest.TestCase):
    def test_reference(self):
        core = Core()
        for i, (pins, post, pre) in enumerate(plan().rows, 1):
            _, actual_post, actual_pre = core.step(pins)
            if i > 1:
                self.assertEqual(pre, actual_pre, f"before {i}")
            self.assertEqual(post, actual_post, f"after {i}")

    def test_same_edge_and_return(self):
        cases = plan()
        prefix = cases.rows[:cases.start["stalled_redirect"]-1]
        traps = [(i, pre["pc"], post["mepc"], post["mcause"]) for i, (_, post, pre)
                 in enumerate(prefix, 1) if pre["trap"]]
        self.assertEqual(traps, [(i, NEXT, NEXT, 0x80000000 | code)
                                 for i, code in [(16, 11), (20, 11), (24, 3), (28, 7)]])
        pins, _, before = prefix[15]
        self.assertEqual((before["rsp_ready"], pins["rsp_valid"], pins["rsp_error"]), (1, 1, 1))

    def test_redirect(self):
        cases = plan()
        rows = cases.rows[cases.start["stalled_redirect"]-1:cases.start["fetch_and_data_stalls"]-1]
        entry, = [(before, after) for _, after, before in rows if before["trap"]]
        self.assertEqual([obs["addr"] for obs in entry], [NEXT, NEXT])
        self.assertEqual(entry[1]["mepc"], PC+8)
        self.assertTrue(any(p["rsp_valid"] and p["rdata"] == WRONG for p, _, _ in rows))
        self.assertFalse(any(obs["write_en"] or obs["insn"] == WRONG for _, _, obs in rows))
