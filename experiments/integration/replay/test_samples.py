"""Recompute the decision from both complete archives, keeping every observation."""
import unittest

from ...stage83legacy import read
from . import HERE
from .diagnose import diagnose
from .report import report


class Samples(unittest.TestCase):
    def test_two_complete_views(self):
        result = report()
        self.assertEqual(result["sample_sha256"], "9c16b87f56481629f6a723876a0ceac6ab6e2b1a46a9e1dd45a8fdd798e2afdf")
        self.assertEqual(set(result["arms"]), {"direct", "ready"})
        self.assertEqual(result["bindings"]["risks"], [])
        for mode, arm in result["arms"].items():
            self.assertEqual((arm["processes"], arm["timed_requests"]), (3060, 21420))
            self.assertEqual(arm["matched_observations"], 88381368)
            items = [point for groups in arm["windows"].values()
                     for positions in groups.values() for point in positions.values()]
            self.assertEqual(len(items), 70)
            self.assertTrue(all("tail" in item and "peak" in item for item in items))
            self.assertEqual(sum("wall" in item and "cpu" in item for item in items), 20)
            self.assertEqual(len(arm["startup"]["groups"]), 10)
        self.assertFalse(result["passed"])
        measured = diagnose(read(HERE / "samples.json.gz"), result)
        for mode, expected in (("direct", 2), ("ready", 5)):
            decision = result["arms"][mode]["decision"]
            self.assertEqual(decision["long_not_confirmed"], [])
            self.assertEqual(len(decision["risks"]), expected)
            self.assertEqual(len(result["arms"][mode]["startup"]["risks"]), 6 if mode == "ready" else 0)
            for cpu, case, phase, risk in decision["risks"]:
                self.assertEqual((phase, risk), ("source", "tail"))
                metrics = measured[mode][f"{cpu}.{case}"]
                self.assertGreater(metrics["wall"]["p95_pct"], 5)
                self.assertGreater(metrics["cpu"]["p95_pct"], 5)
                self.assertLess(metrics["wait"]["p95_pct"], 0)
