from itertools import islice
import unittest

from . import choose, expected, lane, same, stimuli


class OracleTests(unittest.TestCase):
    def test_merged_lanes_and_mux_are_different_with_unknowns(self):
        self.assertEqual(lane("x", "1", "1"), "x")
        self.assertEqual(choose("x", "1", "1"), "1")
        self.assertEqual(lane("z", "0", "0"), "0")
        self.assertEqual(lane("0", "z", "1"), "x")
        self.assertEqual(choose("z", "z100", "z101"), "z10x")
        self.assertEqual(same("x0", "x1"), "0")
        self.assertEqual(same("z0", "10"), "x")

    def test_partial_writes_reset_and_array_retention(self):
        for mode in ("rising", "falling", "none"):
            params = mode, "mask", 4, 3
            trace = expected(*params, stimuli(*params))
            posts = [row[2] for row in islice(trace, 11)]
            reset = ["0000", "0x1z"] if mode != "none" else ["0x1z", "1111"]
            self.assertEqual(posts, ["xxxx", "xxxx", "1111", "xxxx", "1111",
                                     "x0x0", "x1xx", "x1xx", "0x1z"] + reset)

    def test_known_out_of_bounds_and_unknown_read_hold(self):
        rows = [
            ("0", "1", "10", "1", "10", "1111", "0000"),
            ("0", "x", "11", "1", "11", "1111", "1111"),
            ("0", "0", "10", "0", "00", "0000", "1111"),
            ("0", "1", "10", "0", "00", "0000", "1111"),
            ("0", "1", "11", "1", "11", "1111", "1111"),
        ]
        posts = [(q, held) for _, _, q, _, held in expected("rising", "whole", 4, 3, rows)]
        self.assertEqual(posts, [("1111", "1111"), ("xxxx", "1111"), ("xxxx", "1111"),
                                 ("1111", "1111"), ("0000", "0000")])

    def test_every_four_state_single_bit_transition(self):
        rows = stimuli("rising", "mask", 1, 1)
        groups = set()
        for controls in ("01", "xz"):
            list(islice(rows, 5 if controls == "01" else 2))
            for _ in range(4**8 // 2):
                plant, read, transition, hold, reread = islice(rows, 5)
                self.assertEqual(read, reread)
                self.assertEqual(hold[1], "0")
                self.assertIn(transition[1], controls)
                groups.add((plant[5], *transition))
        self.assertEqual(len(groups), 4**8)
        self.assertIsNone(next(rows, None))
