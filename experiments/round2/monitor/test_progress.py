import unittest

from ...round1.monitor.properties import Difference
from .progress import Progress


class ProgressTest(unittest.TestCase):
    def test_distinguish_inactive_stalled_truncated_and_cancelled(self):
        p = Progress(2)
        p.step(1, 0, 0, True)
        with self.assertRaisesRegex(ValueError, "untriggered"):
            p.report()
        p.step(2, 3, 0, True)
        for i in range(3, 1003):
            p.step(i, 0, 0, False)
        with self.assertRaisesRegex(ValueError, "premise_absent"):
            p.report()
        p.step(1003, 0, 1, True)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            p.report()
        p.cancel()
        with self.assertRaisesRegex(ValueError, "cancelled"):
            p.report()
        self.assertEqual(p.units.cancelled, 2)

    def test_interrupted_premise_then_exact_deadline(self):
        p = Progress(2)
        for i, args in enumerate([(3, 0, False), (0, 1, True), (0, 0, False),
                                  (0, 1, True), (0, 1, True)], 1):
            p.step(i, *args)
        report = p.report()
        self.assertEqual((report["attempts"], report["breaks"], report["drains"]), (2, 1, 1))
        self.assertEqual(report["peak_wait"], 2)
        p.step(6, 1, 0, False)
        with self.assertRaisesRegex(ValueError, "premise_absent"):
            p.report()

    def test_timeout_and_underflow_are_different(self):
        p = Progress(2)
        p.step(1, 2, 0, False)
        p.step(2, 0, 0, True)
        with self.assertRaises(Difference) as caught:
            p.step(3, 0, 1, True)
        self.assertEqual(caught.exception.key, (3, "after", "pending", 0, 1))
        self.assertEqual(p.last, "timeout")
        p = Progress(1)
        with self.assertRaisesRegex(Difference, "balance"):
            p.step(1, 1, 1, True)
        self.assertEqual(p.last, "imbalance")
