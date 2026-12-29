"""Hand-selected transfer checks and repeatable coverage for both queue sizes."""

import json
import unittest
from itertools import islice
from pathlib import Path

from .oracle import generate


ARCHIVE = Path(__file__).resolve().parents[3] / "docs/measurements/stage-102/stream/expected.json"


class Telemetry(unittest.TestCase):
    def test_startup_stall_restart_and_credit(self):
        events = list(islice(generate(4, 4, 8192), 3 * 49))
        before = [out for _, out in events[::3]]
        after = [out for _, out in events[1::3]]
        self.assertEqual(after, [out for _, out in events[2::3]])
        self.assertEqual([row["ready_a"] for row in after[:5]], [0, 0, 0, 0, 1])
        # A and B first write at t=5. Two observations, then fetch A at 8.
        self.assertEqual([row["valid_tx"] for row in after[5:9]], [0, 0, 0, 1])
        self.assertEqual([row["ready_a"] for row in after[8:11]], [0, 0, 1])
        self.assertEqual([row["ready_b"] for row in after[8:11]], [0, 0, 0])

        def tx(row):
            return tuple(row[key + "_tx"] for key in
                         ("valid", "source", "seq", "prior", "data", "last", "sent"))

        self.assertEqual(tx(after[9]), (1, 0, 1, 0, 0x7d, 0, 0))
        self.assertEqual(tx(after[10]), (1, 0, 1, 0, 0x5e, 1, 0))
        self.assertEqual(tx(before[11]), (0,) * 7)
        self.assertEqual(tx(after[12]), tx(after[10]))
        self.assertEqual(tx(after[13]), (0, 0, 0, 0, 0, 0, 1))
        self.assertEqual(tx(after[14]), (1, 1, 1, 0, 0x7d, 0, 1))
        self.assertEqual((before[16]["sent_tx"], after[16]["sent_tx"]), (1, 0))
        self.assertEqual(tx(before[17]), (1, 1, 1, 0, 0x5d, 1, 0))
        # No TX edge at 33: clear masks the pins but cannot reset sent.
        self.assertEqual(tx(after[33]), (0, 0, 0, 0, 0, 0, 1))
        self.assertEqual(tx(before[34]), (1, 0, 2, 1, 0x5e, 1, 1))
        self.assertEqual(tx(after[47]), (1, 1, 2, 1, 0x5d, 1, 1))
        self.assertFalse(any(before[48].values()))

    def test_edits_on_accepted_bytes(self):
        # At cold reset the two sources have accepted 6 and 5 records.
        # Thus A's 263rd and B's 262nd are visit 257 of the new hot buckets.
        for opts in ({}, {"tag_bits": 9}, {"extra": True}):
            captured = {(0, 263): [], (1, 262): [], (0, 513): [], (1, 478): []}
            events = generate(4, 4, 8192, **opts)
            for (pins, out), (edge, _), _ in zip(events, events, events):
                key = out["source_tx"], out["seq_tx"]
                if key in captured and not edge["clk_tx"] and pins["ready_tx"] and out["valid_tx"]:
                    captured[key].append((out["data_tx"], out["last_tx"], out["prior_tx"]))
            high = 256 if "tag_bits" in opts else 0
            self.assertEqual(captured[0, 263], [(0x40, 1, high)])
            self.assertEqual(captured[1, 262], [(0x41, 1, high)])
            for key in ((0, 513), (1, 478)):
                encoded = [(0x7d, 0), (0x31, 1)] if "extra" in opts else [(0x11, 1)]
                self.assertEqual([beat[:2] for beat in captured[key]], encoded)

    def test_frozen_counts_and_coverage(self):
        archive = json.loads(ARCHIVE.read_text())
        for case, bins, depth in (("small", 4, 4), ("large", 64, 16)):
            for name, opts in (("short", {}), ("long", {}),
                               ("local", {"extra": True}), ("wide", {"tag_bits": 9})):
                with self.subTest(case=case, trace=name):
                    rounds = 262144 if name == "long" else 8192
                    stats = {}
                    events = generate(bins, depth, rounds, stats=stats, **opts)
                    self.assertEqual(sum(1 for _ in events), 3 * rounds)
                    self.assertEqual(archive[case][name], stats)
                    self.assertEqual(stats["sent_wraps"], int(name == "long"))
                    self.assertEqual(stats["bytes"], stats["prefixes"] +
                                     stats["delivered_a"] + stats["delivered_b"])
                    for key in ("clear_after_prefix", "clear_with_peer_stopped",
                                "cancelled_after_prefix", "stalled_after_prefix", "empty_polls"):
                        self.assertGreater(stats[key], 0)
                    for src in "ab":
                        self.assertEqual(stats[f"bins_written_{src}"], bins)
                        self.assertEqual(stats[f"bins_observed_{src}"], bins)
                        for key in ("full_blocks", "wins_contested", "clears", "cancelled"):
                            self.assertGreater(stats[f"{key}_{src}"], 0)
