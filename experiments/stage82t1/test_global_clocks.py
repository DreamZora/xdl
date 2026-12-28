"""Exercise nominal global network limits and invalid budget attribution offline."""
from decimal import Decimal
import gzip
import json
import unittest

from .global_clocks import HERE, OUTPUT, PERIODS, SPEC, assess, collect


class GlobalClocks(unittest.TestCase):
    def test_all_clocks(self):
        result = collect()
        self.assertEqual(result, json.loads(OUTPUT.read_bytes()))
        self.assertEqual((SPEC["max_mhz"], SPEC["min_pulse_ps"], SPEC["max_skew_ps"]), (275, 880, 727))
        for mode, cases in result["layouts"].items():
            for label, row in cases.items():
                rapid = label == "fast"
                self.assertEqual(row["status"], "violated" if rapid else "incomplete")
                for k, clk in row["clocks"].items():
                    sample = k == "sample_clk"
                    long_feed = mode == "initial" and label in ("seed42", "seed43") and not sample
                    self.assertEqual(clk["steps_ps"], [1022 if long_feed else 700, 617, 308])
                    self.assertEqual(clk["sinks"], 72 if sample else 31)
                    self.assertEqual(clk["edge"], "posedge" if sample else "negedge")
                    self.assertEqual(clk["mhz"], 1000 if rapid else 50 if sample else 40)
                    pulse = 500 if rapid else 10000 if sample else 12500
                    self.assertEqual((clk["high_ps"], clk["low_ps"]), (pulse, pulse))
                    self.assertEqual(clk["frequency_in_range"], not rapid)
                    self.assertEqual(clk["nominal_pulse_in_range"], not rapid)
                    self.assertEqual(clk["table"] is not None, sample)
                    for data in [clk["sdf"]] + ([clk["table"]] if sample else []):
                        self.assertEqual(Decimal(data["nominal_ps"])-Decimal(data["with_skew_ps"]), 727)
                        self.assertEqual(data["negative"], data["pairs"] if rapid else 0)
                        self.assertEqual(data["feedback"], (10 if mode == "initial" else 11) if sample else 22)

    def test_reject_bad_scope(self):
        path = HERE/"evidence/initial-seed41-paths.json.gz"
        doc = json.loads(gzip.decompress(path.read_bytes()))
        pin = next(iter(doc["clocks"].values()))
        same = next(p for p in doc["paths"] if p["class"] == "internal")
        reset = next(p for p in doc["paths"] if p["class"] == "async_sr")
        cdc = next(p for p in doc["paths"] if p["class"] == "cross")
        for obj, field, value in [
            (pin, "edge", "both"), (pin, "start", "other/D_IN_0"),
            (same, "slack_ps", same["slack_ps"]-727), (same, "capture", "other"),
            (reset, "slack_ps", 1), (cdc, "class", "internal")
        ]:
            with self.subTest(field=field, value=value):
                saved = obj[field]
                obj[field] = value
                with self.assertRaises(ValueError):
                    assess(doc, PERIODS)
                obj[field] = saved
        same["hold_slack_ps"] = 1
        with self.assertRaisesRegex(ValueError, "unsupported hold"):
            assess(doc, PERIODS)
