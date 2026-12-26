"""Check arithmetic boundaries, flow control and cancellation without a compiler."""
import unittest

from .fixed import audit, directed, mac, result, rounded, suite


class FixedPoint(unittest.TestCase):
    def test_signed_wide_and_rounding(self):
        self.assertEqual(mac(dict(a=128, b=128, addend=32767)), 49151)
        self.assertEqual(mac(dict(a=128, b=127, addend=32768)), -49024)
        for sign in (-1, 1):
            for raw, expected in ((63, 0), (64, 0), (65, 1), (191, 1), (192, 2),
                                  (193, 2), (320, 2), (448, 4)):
                self.assertEqual(rounded(sign * raw), sign * expected)
        for raw, expected in ((16191, 126), (16192, 126), (16193, 127),
                              (16319, 127), (16320, 127), (32767, 127),
                              (-16319, 129), (-16320, 128), (-16448, 128),
                              (-16449, 128), (-32768, 128)):
            self.assertEqual(result(dict(a=0, b=0, addend=raw & 65535)), expected)

    def test_all_reachable_wide_sums(self):
        # The entire interval is dense. For negative totals, Python's floor
        # and the oracle's magnitude-based division have different remainders.
        for n in range(-49024, 49152):
            q, r = divmod(n, 128)
            self.assertEqual(rounded(n), q + (r > 64 or (r == 64 and q % 2)))

    def test_timing_and_traffic(self):
        rows, stats = suite()
        self.assertEqual(len(rows), 1767)
        self.assertEqual(len(list(directed())), 209)
        self.assertEqual((stats["accepted"], stats["delivered"], stats["cancelled"]),
                         (1222, 1207, 15))
        for key in ("simultaneous", "blocked_outputs", "idle_inputs",
                    "negative_ties", "positive_ties", "clipped_low", "clipped_high"):
            self.assertGreater(stats[key], 0)
        self.assertEqual(rows[3][2]["valid_out"], 0)
        self.assertEqual(rows[3][1]["seq_out"], 1)
        for pins, after, before in rows[4:7]:
            self.assertEqual((pins["seq_in"], before["ready_in"], before["seq_out"]), (4, 0, 1))
            self.assertEqual(after, before)
        self.assertEqual([r[1]["y"] for r in rows[7:12]], [2, 0, 254, 127, 128])
        self.assertEqual([r[2]["seq_out"] for r in rows[7:12]], [1, 2, 3, 4, 5])

    def test_old_head_does_not_transfer_on_reset(self):
        rows, _ = suite()
        edges = [(before, after) for pins, after, before in rows
                 if pins["rst"] and pins["ready_out"] and before["valid_out"]]
        self.assertTrue(edges)
        for before, after in edges:
            self.assertGreater(before["seq_out"], 0)
            self.assertEqual(after, dict(ready_in=1, valid_out=0, seq_out=0, y=0))

    def test_audit_rejects_repetition_stall_violation_and_truncation(self):
        rows, _ = suite()
        rows[8][2]["seq_out"] = 1
        with self.assertRaisesRegex(ValueError, "expected tag=2"):
            audit(rows)
        rows[8][2]["seq_out"] = 2
        rows[6][2]["y"] = 1
        with self.assertRaisesRegex(ValueError, "changed output"):
            audit(rows)
        with self.assertRaisesRegex(ValueError, "undrained"):
            audit(suite()[0][:10])
