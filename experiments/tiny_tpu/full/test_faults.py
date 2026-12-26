"""The feedback from a bad port must precede or coincide with a bad C value."""
import unittest

from .faults import predictions, vectors


class FaultExpectations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = list(vectors())

    def test_preserve_inputs_and_locate_first_fault(self):
        for mode, expected in (("bad_sign", (12, "dbg_west")),
                               ("late_last", (34, "c_buf")),
                               ("swap_rows", (6, "dbg_weight")),
                               ("swap_columns", (6, "dbg_weight")),
                               ("swap_axes", (142, "dbg_west"))):
            changed, first = predictions(mode, self.rows)
            self.assertEqual(first[:2], expected)
            self.assertEqual(changed[:first[0]-1], self.rows[:first[0]-1])
            self.assertEqual([x["inputs"] for x in changed], [x["inputs"] for x in self.rows])
            self.assertTrue(all(not any(x["expect"].values()) for x in changed
                                if not x["inputs"]["rst_n"]))

    def test_prefix_cannot_pass(self):
        with self.assertRaisesRegex(ValueError, "complete"):
            predictions("bad_sign", self.rows[:-1])

    def test_late_word_survives_one_extra_edge(self):
        changed, _ = predictions("late_last", self.rows)
        self.assertEqual(changed[33]["expect"]["c_buf"] >> 480, 0)
        self.assertEqual(changed[34]["expect"]["c_buf"] >> 480, 0)
        self.assertEqual(changed[35]["expect"]["c_buf"] >> 480, 2**32-16)
