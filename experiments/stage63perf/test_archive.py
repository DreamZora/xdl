"""Audit complete pairs and recompute the timing summary from nanosecond samples."""
from collections import Counter
import json
from statistics import median
import unittest

from .__main__ import COLS, FORMATS, HERE, PROJECTS, order, sources, summary


class BudgetCost(unittest.TestCase):
    def test_order(self):
        for direction in (0, 1):
            first = Counter(order(i)[0] for i in range(direction, 120, 2))
            self.assertEqual(first, dict.fromkeys(COLS, 15))
        for i in range(120):
            self.assertCountEqual(order(i), COLS)

    def test_pairs(self):
        runs = [json.loads((HERE/f"{name}.json").read_bytes()) for name in ("first", "second")]
        self.assertEqual(runs[0]["compiler"], runs[1]["compiler"])
        self.assertEqual(runs[0]["host"]["cpu"], runs[1]["host"]["cpu"])
        self.assertNotEqual(runs[0]["host"]["start"], runs[1]["host"]["start"])
        for run in runs:
            self.assertEqual(run["columns"], COLS)
            self.assertEqual(run["inputs"], sources())
            for task in PROJECTS:
                case = run[task]
                self.assertEqual(set(case["hardware"]), set(FORMATS))
                self.assertEqual(len(set(case["timing"].values())), 2)
                for field in ("responses", "timing", "hardware"):
                    self.assertEqual(case[field], runs[0][task][field])
                self.assertEqual(set(case["responses"]), {f"{c}/{i}" for c in COLS for i in (0, 1)})
                self.assertEqual(len(case["ns"]), 120)
                self.assertTrue(all(len(row) == 4 and all(type(n) is int and n > 0 for n in row)
                                    for row in case["ns"]))
                self.assertEqual(case["summary"], summary(case["ns"]))
                for key, col in zip(COLS, zip(*case["ns"], strict=True), strict=True):
                    self.assertEqual(case["summary"][key]["p95"], sorted(col)[113])
                    self.assertEqual(case["summary"][key]["p50"], median(col))
