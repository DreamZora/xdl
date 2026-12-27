"""Negative controls for the event audit alone, bypassing --sim checks."""
import unittest

from ...rv32.isa.cases import stops
from . import schedule
from .events import inspect


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.case = next(c for c in stops() if c.name == "fetch_end")
        self.rows = schedule(self.case, True, "held")

    def audit(self):
        return inspect(self.case, self.rows, True, "held")

    def test_drain_error(self):
        result = self.audit()
        self.assertEqual((result["commits"], result["held_offers"], result["overlaps"],
                          result["discarded_errors"], result["traps"]), (2, 2, 0, 1, 1))

    def test_missed_write(self):
        first = next(b for _, _, b in self.rows if b["retire"])
        first["rd_we"] = 0
        with self.assertRaisesRegex(ValueError, "commit 0.*rd_we"):
            self.audit()

    def test_early_consume(self):
        bad = next(p for p, _, b in self.rows if b["rsp_ready"] and not p["rsp_valid"])
        bad["rsp_valid"] = 1
        with self.assertRaisesRegex(ValueError, "different response"):
            self.audit()

    def test_corrupt_trap(self):
        self.rows[-1][1]["mtval"] = 0
        with self.assertRaisesRegex(ValueError, "incorrect saved trap state"):
            self.audit()

    def test_incomplete(self):
        self.rows.pop()
        with self.assertRaisesRegex(ValueError, "incomplete program"):
            self.audit()
