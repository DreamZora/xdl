"""Freeze the independent manager's collisions, cancellation and lane coverage."""
from collections import Counter
import unittest

from .device import BASE, CLEAR, DECERR, FAULT, INPUTS, OUTPUTS, SLVERR, vectors


class DeviceTest(unittest.TestCase):
    def test_overlapping_channels(self):
        rows = list(vectors())
        # The old value remains live on R as a second write changes storage.
        old, update, repeat = rows[2][1], rows[7][1], rows[11][1]
        self.assertEqual((old["image"], old["effects"], old["rdata"]), (0x12345678, 1, 0))
        self.assertTrue(all(after == before == old for _, after, before in rows[3:6]))
        self.assertEqual((update["image"], update["effects"], update["rdata"]),
                         (0x00BB00DD, 3, 0x12345678))
        self.assertEqual(rows[11][2]["rdata"], 0x12345678)
        self.assertEqual((repeat["image"], repeat["effects"]), (0xDEBBBEDD, 4))
        self.assertEqual(rows[12][1]["rdata"], 0xDEBBBEDD)
        self.assertEqual(rows[12][1]["image"], 0)

    def test_mask_and_delivery_order(self):
        # Track actual handshakes. An offer followed by a stall is not a transfer.
        aw = w = None
        seen = set()
        for i, (p, after, before) in enumerate(vectors()):
            if p["rst"]:
                aw = w = None
                continue
            if p["awvalid"] and before["awready"]:
                self.assertIsNone(aw)
                aw = i, p["awaddr"]
            if p["wvalid"] and before["wready"]:
                self.assertIsNone(w)
                w = i, p["wdata"], p["wstrb"]
            if aw is None or w is None:
                continue
            (a_tick, address), (d_tick, value, mask) = aw, w
            aw = w = None
            self.assertTrue(after["bvalid"])
            if address != BASE:
                self.assertEqual(after["bresp"], SLVERR if address in (CLEAR, FAULT) else DECERR)
                continue
            self.assertEqual(after["bresp"], 0)
            seen.add(((a_tick > d_tick) - (a_tick < d_tick), mask))
            if p["arvalid"] and before["arready"] and p["araddr"] == CLEAR:
                continue  # Simultaneous clear sampled separately above.
            bits = sum(255 << (8 * lane) for lane in range(4) if mask & (1 << lane))
            self.assertEqual(after["image"], (value & bits) | (before["image"] & ~bits))
            self.assertEqual(after["effects"] - before["effects"], int(mask != 0))
        self.assertEqual(seen, {(order, mask) for order in (-1, 0, 1) for mask in range(16)})

    def test_cancellation_and_response_counts(self):
        cancelled, replies = [], Counter()
        for index, (p, after, before) in enumerate(vectors()):
            self.assertEqual(p.keys(), INPUTS.keys())
            self.assertEqual(before.keys(), OUTPUTS.keys())
            self.assertEqual(after.keys(), OUTPUTS.keys())
            if p["rst"]:
                if index:
                    cancelled.append(tuple(before[k] for k in ("awready", "wready", "bvalid", "rvalid")))
                self.assertEqual(after, dict(dict.fromkeys(OUTPUTS, 0), awready=1, wready=1, arready=1))
                continue
            for channel in ("r", "b"):
                if p[channel + "ready"] and before[channel + "valid"]:
                    replies[channel, before[channel + "resp"]] += 1
                    if channel == "r" and before["rresp"]:
                        self.assertEqual(before["rdata"], 0)
        self.assertEqual(cancelled, [(0, 1, 0, 0), (1, 0, 0, 0), (0, 0, 1, 1)])
        self.assertEqual(replies, {("b", 0): 53, ("b", 2): 4, ("b", 3): 4,
                                   ("r", 0): 57, ("r", 2): 2, ("r", 3): 4})
