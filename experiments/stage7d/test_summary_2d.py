"""The profile residual includes the two new clocks. Plan shape is stable across probes."""

import unittest
from unittest.mock import patch

from . import summary_2d as report


class PlanSummary(unittest.TestCase):
    def test_residual_is_counted_once(self):
        row = dict(samples=5, settles=9, encoded_bytes=70, kernel_ns=80, instrumented_ns=100,
                   settle_ns=20, observe_ns=12, commit_ns=6, dispatch_ns=62,
                   validate_ns=22, drive_ns=10)
        self.assertEqual(report.intervals(row, True, 70), [20, 12, 6, 22, 10, 30])
        for field, value in (("drive_ns", 41), ("commit_ns", -1), ("settles", 5),
                             ("encoded_bytes", 42), ("instrumented_ns", 99)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                report.intervals(row | {field: value}, True, 70)

    def test_probe_identity_follows_each_revision_across_runs(self):
        pairs = {name: dict(baseline=a, candidate=b, encoded_bytes=1)
                 for name, (a, b) in report.PAIRS.items()}
        shared = dict(probe="new", encoded_bytes=1)
        report.check_probes(pairs, shared)
        pairs["dispatch"]["baseline"] = "compiled"
        with self.assertRaisesRegex(ValueError, "dispatch"):
            report.check_probes(pairs, shared)

    def test_shapes_agree_across_comparisons(self):
        compact = dict(nodes="11", slots="15", instructions="11")
        final = dict(nodes="11", slots="10", instructions="3")
        groups = {"compact": {("counter", "candidate"): [compact]},
                  "compiled": {("counter", "baseline"): [compact], ("counter", "candidate"): [final]},
                  "overall": {("counter", "candidate"): [final]}}
        for name in report.PAIRS.keys() - groups.keys():
            groups[name] = {("counter", side): [final] for side in report.BUILDS}
        with patch.object(report, "CASES", ["counter"]):
            report.check_shapes(groups, {("counter",): [final]})
            with self.assertRaisesRegex(ValueError, "counter"):
                report.check_shapes(groups, {("counter",): [compact]})
