import unittest

from ..full.oracle import CLEAR
from ..oracle import trace, unpack
from .oracle import events, samples, workload


class Schedule(unittest.TestCase):
    def setUp(self):
        self.rows = list(events())
        self.cycles = samples(self.rows)

    def test_original_timing_and_numerics(self):
        self.assertEqual(workload(self.rows), dict(starts=55, done=54, complete=53,
                                                  edges=870, events=1746))
        for (inputs, result), sample in zip(self.cycles, trace(), strict=True):
            sample.check(result["done"], unpack(result["c_buf"], 32))
            self.assertEqual(inputs["rst"], 1 - sample.rst_n)
            if sample.rst_n:
                self.assertEqual(inputs["start"], sample.start)
                self.assertEqual(unpack(inputs["a_in"], 8), sample.a)
                self.assertEqual(unpack(inputs["b_in"], 8), sample.b)
        # First matrix is -I × [1..16]. First done still exposes the reset
        # value in the last slot. Final delivery must occur after this event.
        self.assertEqual(self.cycles[15][1]["done"], 1)
        self.assertEqual(unpack(self.cycles[15][1]["c_buf"], 32)[15], 0)
        self.assertEqual(self.cycles[16][1]["done"], 0)
        self.assertEqual(unpack(self.cycles[16][1]["c_buf"], 32)[15], -16)

    def test_reset_cancels_launch_and_inflight_state(self):
        self.assertTrue(all(v is None for v in self.rows[0]["expect"].values()))
        aborted = []
        for i, (p, after) in enumerate(self.cycles):
            if p["rst"]:
                self.assertEqual(after, CLEAR)
                self.assertEqual(self.cycles[i+1][0]["start"], 1)
                if i:
                    self.assertEqual(p["start"], 1)
                    old = self.cycles[i-1][1]
                    aborted.append((old["dbg_fsm_state"], old["done"]))
        self.assertEqual(aborted, [(1, 0), (0, 1)])

    def test_pulses_do_not_clear_or_advance(self):
        pulses = []
        for i, row in enumerate(self.rows[1:], 1):
            p = row["inputs"]
            if p["rst"] and p["clk"] and self.rows[i-1]["inputs"]["clk"]:
                expected = self.rows[i-1]["expect"]
                self.assertNotEqual(expected, CLEAR)
                self.assertEqual(row["expect"], expected)
                self.assertEqual(self.rows[i+1]["expect"], expected)
                self.assertEqual(self.rows[i+1]["inputs"]["rst"], 0)
                pulses.append((expected["dbg_fsm_state"], expected["done"]))
        self.assertEqual(pulses, [(1, 0), (2, 0), (0, 1)])

    def test_dropped_observation_fails_coverage(self):
        with self.assertRaises(ValueError):
            workload(self.rows[:10] + self.rows[11:])
