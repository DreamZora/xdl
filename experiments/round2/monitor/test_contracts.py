from copy import deepcopy
from dataclasses import replace
import unittest

from ...round1.monitor.properties import Difference
from .check import named, pins
from .workloads import workloads


class Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {c.name: c for c in workloads()}

    def test_covered_bindings(self):
        self.assertEqual(len(self.cases), 9)
        for name, case in self.cases.items():
            with self.subTest(name=name):
                counts = named(case.binding, case.rows, case.rows)
                self.assertGreater(counts["held_cancelled"], 0)
                self.assertGreater(counts["stalled_last"], 0)
                p = counts["progress"]
                self.assertEqual(p["credited"], p["debited"] + p["cancelled"])
                self.assertEqual(p["peak_wait"], p["bound"])
                self.assertEqual(p["drains"] + p["breaks"], p["attempts"])

    def test_last_handshake_must_precede_completion(self):
        case = self.cases["writeback"]
        trace = deepcopy(case.fault_rows)
        i = next(i for i, (p, _, b) in enumerate(trace) if b and b["last"] and not p["ready_out"])
        trace[i][1]["finished"] = 1
        with self.assertRaises(Difference) as caught:
            named(case.binding, trace, case.fault_rows)
        self.assertEqual(caught.exception.key, (2224, "after", "finished", 0, 1))
        self.assertEqual(caught.exception.rule, "completed")

    def test_stall_and_cancel(self):
        case = self.cases["7x9x8"]
        for sample, field, rule in [(128, "left", "hold"), (130, "valid_out", "cancel")]:
            trace = deepcopy(case.rows)
            trace[sample-1][1][field] ^= 1
            with self.assertRaises(Difference) as caught:
                named(case.binding, trace, case.rows)
            self.assertEqual(caught.exception.rule, rule)
            self.assertEqual(caught.exception.key[:3], (sample, "after", field))

    def test_stability_without_a_golden_payload(self):
        case = self.cases["7x9x8"]
        bad = deepcopy(case.rows)
        bad[127][1]["left"] = 7
        pins(bad, bad)  # The same bug in a golden file defeats equality.
        with self.assertRaises(Difference) as caught:
            named(case.binding, bad, bad)
        self.assertEqual(caught.exception.key, (128, "after", "left", 6, 7))
        self.assertEqual(caught.exception.rule, "hold")

    def test_tighter_deadlines_fail_on_the_unmodified_trace(self):
        for name, first in (("rle0", 31), ("rle1", 31), ("rle3", 31), ("writeback", 2520)):
            case = self.cases[name]
            early = replace(case.binding, bound=case.binding.bound - 1)
            with self.subTest(name=name), self.assertRaises(Difference) as caught:
                named(early, case.rows, case.rows)
            self.assertEqual(caught.exception.key, (first, "after", "pending", 0, 1))
            self.assertEqual(caught.exception.rule, "drain")

    def test_visible_and_hidden_corruption(self):
        case = self.cases["rle1"]
        trace = deepcopy(case.rows)
        trace[1][1]["last_out"] = 1  # No valid record at this instant.
        named(case.binding, trace, case.rows)
        with self.assertRaises(Difference) as caught:
            pins(trace, case.rows)
        self.assertEqual(caught.exception.key, (2, "after", "last_out", 0, 1))
        trace[2][1]["last_out"] = 0
        with self.assertRaises(Difference) as caught:
            named(case.binding, trace, case.rows)
        self.assertEqual(caught.exception.key, (3, "after", "last_out", 1, 0))
