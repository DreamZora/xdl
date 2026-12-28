"""Keep workload identity, admission, timing and risk repetition independent."""
import unittest

from ...stage74 import encoded
from ...stage83legacy import read
from . import FOLDER, check_pair, compare, review


class Repeat(unittest.TestCase):
    def test_other_cpu_and_different_metrics_are_not_repeats(self):
        a = [("10", "pipe", "reuse", "tail"), ("12", "pipe", "error", "peak")]
        b = [("12", "pipe", "reuse", "tail"), ("12", "pipe", "error", "tail"),
             ("10", "pipe", "error", "tail")]
        delta = compare(a, b)
        self.assertFalse(delta["repeated"])
        self.assertEqual(delta["other_cpu"], b[:1])
        self.assertEqual(delta["both_new_windows"], [("pipe", "error", "tail")])
        self.assertEqual(compare(a, a)["repeated"], a)

    def test_reject_wrong_load_overlap_or_changed_input(self):
        old = dict(inputs={}, controls={}, timed={}, tools={}, kernel="k", python="p",
                   intervals={"12": {"end_ns": 10}})
        new = dict(old, intervals={"10": {"start_ns": 20}})
        gate = dict(time_ns=15, load1=11.99)
        check_pair(old, new, gate)
        for changed in (dict(gate, load1=12), dict(gate, time_ns=20), dict(gate, time_ns=9)):
            with self.assertRaises(ValueError):
                check_pair(old, new, changed)
        with self.assertRaises(ValueError):
            check_pair(old, dict(new, inputs={"extra": True}), gate)

    def test_both_complete_acquisitions(self):
        decision = review()
        self.assertEqual(encoded(decision), encoded(read(FOLDER / "decision.json")))
        self.assertFalse(decision["first"]["trial_pass"])
        self.assertFalse(decision["second"]["trial_pass"])
        self.assertEqual(decision["second"]["long_not_confirmed"], [])
        risks = decision["risks"]
        self.assertEqual(risks["repeated"], [("12", "pipe", "cold", "tail")])
        self.assertEqual(risks["second_only"], [("10", "mixed", "cold", "tail")])
        self.assertEqual(len(risks["first_only"]), 13)
        self.assertFalse(risks["both_new_windows"])
        self.assertFalse(risks["other_cpu"])
