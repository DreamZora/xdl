import unittest
from unittest.mock import patch

from .measure import DIVISORS, TASKS, measure, workload
from .oracle import TOP


class MeasurementTests(unittest.TestCase):
    def test_first_frame_and_failure_have_distinct_endpoints(self):
        for div in DIVISORS:
            first = workload("first", div)
            fault = workload("fault", div)
            self.assertEqual(len(first.inputs), 3 + 10*div)
            self.assertEqual(fault.inputs, first.inputs[:-1])
            self.assertEqual(fault.expected, first.expected[:-1])
            self.assertEqual(first.expected[-1][-1], 0)
            self.assertEqual(fault.expected[-1][-1], 1)
            self.assertEqual(workload("burst", div).counts["complete"], 256)

    def test_every_round_includes_three_paths_with_separate_peak_probes(self):
        def fake(*args, peak=False):
            return 1024 if peak else dict(tool_ns=4, verify_ns=2, total_ns=6)

        with patch("experiments.stage7c.measure.trial", side_effect=fake):
            rows = list(measure(TOP, 2, 1))
        self.assertEqual(len(rows), 30)
        for task in TASKS:
            for div in DIVISORS:
                group = [r for r in rows if r["task"] == task and r["div"] == div]
                self.assertEqual([r["position"] for r in group[:3]], [1, 2, 3])
                self.assertEqual({r["target"] for r in group[:3]}, {"interpreter", "sv", "v"})
                self.assertEqual([r["round"] for r in group if r["peak_kib"]], [1, 1, 1])
