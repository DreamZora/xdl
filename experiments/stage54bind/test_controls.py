import unittest

from . import controls, predict, stimuli


class ControlTests(unittest.TestCase):
    def test_independent_state_and_controls(self):
        expected = predict(stimuli())
        self.assertEqual(len(expected), 48)
        for lane, scores in controls(expected).items():
            self.assertEqual(scores, {"matched": 16, "mismatches": []}, lane)
        self.assertEqual({(r["after"]["q_l"], r["after"]["q_r"]) for r in expected},
                         {(0, 0), (0, 1), (1, 0), (1, 1)})
        self.assertEqual(expected[0]["after"]["product"], 65025)
        self.assertTrue(all(r["before"]["product"] == r["after"]["product"] for r in expected[1:]))
        for row in expected[1::3]:
            self.assertNotEqual(row["after"]["q_l"], row["after"]["q_r"])
            self.assertEqual(row["after"]["grant"], row["after"]["q_l"])

    def test_masked_reset(self):
        expected = predict(stimuli(), direct=True)
        for lane, scores in controls(expected).items():
            self.assertEqual(scores, {"matched": 14, "mismatches": [12, 13]}, lane)

    def test_broken_seed_not_counted(self):
        expected = predict(stimuli())
        expected[2]["before"]["q_l"] = 1
        with self.assertRaisesRegex(ValueError, "incomplete l"):
            controls(expected)
