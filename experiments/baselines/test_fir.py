"""FIR landmarks computed from the accepted sequence, independently of XUMI."""
import unittest

from .fir import quantize, suite


class FirTests(unittest.TestCase):
    def test_impulse_and_pause(self):
        rows, _ = suite()
        observations = [after for _, after, _ in rows[:8]]
        for i, value in enumerate((0, 64*111, 64*111, -64*101, 64*89, -64*77, 64*65, 0)):
            self.assertEqual(observations[i]["acc"], value % 524288)
        self.assertEqual([p["data_out"] for p in observations],
                         [0, 56, 56, 206, 44, 218, 32, 0])
        self.assertEqual([p["valid_out"] for p in observations], [0, 1, 0, 1, 1, 1, 1, 1])

    def test_rounding_and_clamps(self):
        for k in range(-130, 131):
            for delta, nearest in ((63, k), (64, k if k % 2 == 0 else k+1), (65, k+1)):
                self.assertEqual(quantize(128*k + delta), max(-128, min(127, nearest)))

    def test_reset_clear_and_limits(self):
        rows, counts = suite()
        self.assertEqual(len(rows), 795)
        self.assertEqual(sum(counts[key] for key in ("accepted", "paused", "clears", "resets")),
                         len(rows))
        self.assertEqual((counts["minimum"], counts["maximum"]), (-56526, 56439))
        self.assertEqual(rows[12][1], dict(valid_out=1, data_out=127, acc=56439))
        self.assertEqual(rows[13][1], dict(valid_out=1, data_out=128, acc=524288 - 56526))
        for i in (14, 17, 20):
            self.assertEqual(rows[i][1], dict(valid_out=0, data_out=0, acc=0))
            self.assertEqual(rows[i+1][1], dict(valid_out=1, data_out=0, acc=0))
        for (p, after, before), (_, old, _) in zip(rows[1:], rows):
            self.assertEqual(before, old)
            if p["rst"] or p["clear"]:
                self.assertFalse(any(after.values()))
            elif not p["valid_in"]:
                self.assertEqual(after, dict(before, valid_out=0))
