"""Pin-level landmarks for the scale workload, independent of the generator."""
import unittest
from unittest.mock import patch

from .banks import suite
from .model import Fabric


class Banks(unittest.TestCase):
    def test_two_distinct_words_zero_mask_and_read_clear(self):
        rows, _ = suite(2)
        replies = [(n, owner, p[owner+"rresp"], p[owner+"rdata"])
                   for n, (_, p, _) in enumerate(rows, 1)
                   for owner in ("m0_", "m1_") if p[owner+"rvalid"]]
        self.assertEqual(replies, [
            (25, "m0_", 2, 0), (30, "m1_", 3, 0),
            (35, "m0_", 0, 0x10203001), (40, "m1_", 0, 0x10203082),
            (55, "m1_", 0, 0x10203001), (60, "m0_", 0, 0x10203082),
            (65, "m0_", 0, 0), (70, "m1_", 0, 0x10203082),
        ])
        self.assertEqual(rows[41][0]["m0_awaddr"], 0x1004)
        self.assertEqual(rows[44][1]["m0_bresp"], 2)
        self.assertEqual(rows[51][0]["m1_araddr"], 0x1004)

    def test_scale_neighbors_and_distinct_live_state(self):
        for size in (1, 47, 48, 49):
            with self.subTest(size=size):
                rows, stats = suite(size)
                self.assertEqual(len(rows), 30*size + 11)
                values = [p[m+"rdata"] for _, p, _ in rows for m in ("m0_", "m1_")
                          if p[m+"rvalid"] and not p[m+"rresp"]]
                self.assertEqual(len(set(values[:size])), size)
                self.assertNotIn(0, values[:size])
                self.assertEqual(values[:size], values[size:2*size])
                self.assertEqual(values[2*size:], [values[i] if i % 2 else 0 for i in range(size)])
                self.assertEqual(sum(p["r"] for p in stats["handshakes"].values()), 3*size + 2)
                self.assertEqual(stats["masks"], 2 if size == 1 else 16)
                if size == 48:
                    self.assertEqual(rows[494][1]["m0_rdata"], 0x10203001)
                    self.assertEqual(values[-1], 0xAABBCCB0)

    def test_crossed_neighbor_return_detected_at_first_data_response(self):
        step = Fabric.step

        def crossed(fabric, inputs):
            pins = dict(inputs, s0_rdata=inputs["s1_rdata"], s1_rdata=inputs["s0_rdata"])
            return step(fabric, pins)

        with patch.object(Fabric, "step", crossed), self.assertRaisesRegex(
                ValueError, "sample 36: expected m0 bank 0 reply"):
            suite(2)

    def test_bank_id_limits(self):
        for count in (0, 128):
            with self.assertRaisesRegex(ValueError, "bank workload"):
                suite(count)
