from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import unittest

from ..baselines import rle
from ..stage6a.oracle import vectors_text
from .oracle import DEPTHS, audit, signature, suite


class Contracts(unittest.TestCase):
    def test_identical_handshakes_and_frame_contents(self):
        frames = list(rle.frames())
        accepted = [None] + [(b, int(i+1 == len(frame))) for frame in frames
                             for i, b in enumerate(frame)]
        delivered = [None] + [rec for frame in frames for rec in rle.records(frame)]
        hashes = {}
        for depth in DEPTHS:
            rows, phases = suite(depth)
            stats = phases["frames"]
            self.assertEqual(stats["accepted_sha256"], signature(accepted))
            self.assertEqual(stats["delivered_sha256"], signature(delivered))
            self.assertEqual(stats["max_drain"], depth + 2)
            self.assertEqual(stats["peak_runs"], depth + 2)
            self.assertEqual(phases["capacity"]["peak_bytes"], 255 * (depth + 2))
            self.assertEqual(phases["capacity"]["frames_out"], 7)
            self.assertEqual(phases["reset"]["discarded_bytes"], 3)
            self.assertEqual(phases["reset"]["cancelled"][1]["prefix_bytes"], 2)
            for name, phase in phases.items():
                for label in ("accepted_sha256", "delivered_sha256"):
                    self.assertEqual(hashes.setdefault((name, label), phase[label]), phase[label])
            text = vectors_text(SimpleNamespace(vectors=rows))
            self.assertEqual(sha256(text.encode()).hexdigest(), {
                0: "0157c26864221c2ccd275880ebccbf38f31635c4ad945b65785cdf64afe6c94d",
                1: "2b7f07cdaec209f98ea6114bd919f776077eecebf372d55ac5300f5ea7e13beb",
                3: "1c505f9049b818657eec4b9fc90cfd4d4ac54b4070412620f33df75cac80ec00",
            }[depth])

    def test_output_timing(self):
        for depth in DEPTHS:
            rows, _ = suite(depth)
            edge = 1 + int(depth > 0)
            self.assertFalse(rows[edge][2]["valid_out"])
            self.assertTrue(rows[edge][1]["valid_out"])
            self.assertEqual(rle.output(rows[edge][1]), (128, 1, 1))

    def test_stall_at_both_ends(self):
        rows, _ = suite(3)
        bad = deepcopy(rows)
        bad[3][1]["last_out"] = 0
        with self.assertRaisesRegex(ValueError, "blocked record overwritten"):
            audit(bad, 3)
        bad = deepcopy(rows)
        i = next(i for i, (p, _, b) in enumerate(bad) if p["valid_in"] and not b["ready_in"])
        bad[i+1][0]["data_in"] ^= 1
        with self.assertRaisesRegex(ValueError, "changed input"):
            audit(bad, 3)

    def test_late_drain_and_duplicated_payload(self):
        rows, _ = suite(3)
        idle = next(row for row in rows if not row[0]["rst"]
                    and not row[0]["valid_in"] and row[0]["ready_out"]
                    and not row[1]["valid_out"] and not row[2]["valid_out"])
        with self.assertRaisesRegex(ValueError, "drain deadline"):
            audit(rows[:2] + [idle]*5, 3)
        bad = deepcopy(rows)
        i = next(i for i, (p, _, b) in enumerate(bad) if p["ready_out"] and b["valid_out"]
                 and b["data_out"] == 255)
        bad[i][2]["data_out"] = 128
        with self.assertRaisesRegex(ValueError, "expected|changed output"):
            audit(bad, 3)
