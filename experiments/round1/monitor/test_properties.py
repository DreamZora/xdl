import unittest

from .properties import Balance, Difference, Edge, Event, Hold, require_coverage


class Sampling(unittest.TestCase):
    def test_phase_and_missing_event(self):
        record = Event("update", "before", "v", (("after", "x"),))
        ref = Edge(7, {}, {"x": 6}, {"v": 1, "x": 4})
        self.assertEqual(record.compare(ref, ref), 1)
        for key, obs in [("after.x", Edge(7, {}, {"x": 4}, ref.before)),
                         ("before.v", Edge(7, {}, ref.after, {"v": 0}))]:
            with self.assertRaisesRegex(Difference, key):
                record.compare(obs, ref)
        with self.assertRaisesRegex(ValueError, "untriggered: update"):
            require_coverage({"update": 0, "other": 3})

    def test_hold_includes_first_unblocked_edge(self):
        hold = Hold("v", "r", ("x",))
        payload = dict(v=1, x=4)
        hold.step(Edge(1, {"r": 0}, payload, payload), False)
        change = Edge(2, {"r": 1}, {}, dict(v=1, x=5))
        with self.assertRaisesRegex(Difference, "before.x"):
            hold.step(change, False)
        hold.step(change, True)
        self.assertEqual(hold.step(change, False), 0)

    def test_no_unconditional_progress(self):
        score = Balance(2)
        self.assertEqual(score.status(), "untriggered")
        score.step(1, 1, 0, False)
        for i in range(2, 1002):
            score.step(i, 0, 0, False)
        self.assertEqual(score.status(), "inconclusive")
        score.step(1002, 0, 0, True)
        score.step(1003, 0, 0, False)
        score.step(1004, 0, 0, True)
        with self.assertRaisesRegex(Difference, "1005 drain"):
            score.step(1005, 0, 0, True)

    def test_no_bypass_and_cancel(self):
        score = Balance(2)
        with self.assertRaisesRegex(Difference, "balance"):
            score.step(1, 1, 1, False)
        score.step(2, 2, 0, False)
        score.step(3, 0, 1, True)
        score.reset()
        self.assertEqual(score.cancelled, 1)
        self.assertEqual(score.status(), "untriggered")
        score.step(4, 1, 0, False)
        score.step(5, 0, 1, True)
        self.assertEqual(score.status(), "observed")
