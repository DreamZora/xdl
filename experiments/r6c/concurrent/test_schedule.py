"""Reference-only checks. No Xumi, ORC or hardware tool required."""
from hashlib import sha256
from types import SimpleNamespace
import unittest

from ...stage6a.oracle import vectors_text
from ..protocol import check
from . import VECTORS, timeline
from .jobs import JOBS


class Timing(unittest.TestCase):
    def test_frozen_samples(self):
        self.assertEqual(len(JOBS), 20)
        for ids in (1, 2):
            rows, _ = timeline(ids)
            self.assertEqual(len(rows), 1174)
            data = vectors_text(SimpleNamespace(vectors=rows))
            self.assertEqual(sha256(data.encode()).hexdigest(), VECTORS[ids])
            self.assertEqual([n for n, (p, _, _) in enumerate(rows, 1) if p["rst"]],
                             [1, 474, 551, 615, 686])
            counters = check(rows, depth=2, ids=ids)
            self.assertEqual(counters["peak"], {"read": 2, "write": 2})
            self.assertEqual(counters["cancelled"], {"read": 2, "write": 6})

    def test_simultaneous_channels(self):
        for ids in (1, 2):
            rows, _ = timeline(ids)
            for n, channels in [(109, ("ar", "r")), (119, ("aw", "w", "b"))]:
                pins, _, before = rows[n-1]
                frame = pins | before
                for ch in channels:
                    self.assertTrue(frame[ch+"valid"] and frame[ch+"ready"])
            self.assertTrue(rows[108][0]["rlast"])

    def test_interleave(self):
        for ids in (1, 2):
            rows, origins = timeline(ids)
            accepted = [(o.burst, o.beat) for (p, _, b), o in zip(rows, origins)
                        if p["rvalid"] and b["rready"] and o.job == "paired"]
            expected = ([(i, n) for i in (0, 1) for n in range(4)] if ids == 1 else
                        [(i, n) for n in range(4) for i in (1, 0)])
            self.assertEqual(accepted, expected)
            self.assertEqual([o.burst for o in origins[26:28]], [0, 1] if ids == 1 else [1, 0])
