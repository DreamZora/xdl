import unittest

from xumi_tools.properties import Response
from xumi_tools.verify.formal import Unknown, proved
from xumi_tools.verify.trials import Frame


def evaluate(*events):
    samples = [(1, 0, 0, 0), *events]
    frames = [Frame(i, dict(rst=r, go=en, req=request), dict(ack=response), {})
              for i, (r, en, request, response) in enumerate(samples, 1)]
    return Response("req", "ack", 2, enable="go").check(frames)


class PropertyTests(unittest.TestCase):
    def test_coverage(self):
        self.assertEqual(evaluate()["status"], "not_triggered")
        self.assertEqual(evaluate((0, 1, 1, 1))["status"], "pending")
        for rst, reason in [(0, "premise_lost"), (1, "cancelled")]:
            report = evaluate((0, 1, 1, 0), (0, 1, 0, 0), (rst, 0, 1, 1))
            self.assertEqual(report["status"], "unobserved")
            self.assertEqual(report[reason], 1)
            self.assertEqual(report["triggered"], 1)

    def test_overlap_and_deadline(self):
        request = (0, 1, 1, 0)
        report = evaluate(request, request, (0, 1, 1, 1))
        self.assertEqual((report["fulfilled"], report["pending"]), (2, [4]))
        late = evaluate(request, request, request, (0, 1, 0, 1))
        self.assertEqual(late["status"], "counterexample")
        self.assertEqual(late["first"]["triggered_at"], 2)
        self.assertEqual(late["first"]["sample"], 4)

    def test_unknown_and_interrupted_are_distinct(self):
        with self.assertRaises(TimeoutError):
            proved("Interrupted SAT solver: TIMEOUT!\n")
        with self.assertRaises(Unknown):
            proved("SAT proof finished - UNKNOWN\n")

    def test_invalid_property(self):
        for bound in (False, 0, -1):
            with self.assertRaises(ValueError):
                Response("a", "b", bound)
        with self.assertRaises(ValueError):
            Response((), "b", 1)
