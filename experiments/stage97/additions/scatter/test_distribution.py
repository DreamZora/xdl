"""Check the paired evidence without requiring EDA tools."""

import json
import unittest

from .__main__ import HERE
from .oracle import SHAPES, trace


class Distribution(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = HERE.parents[3] / "docs/measurements/stage-97/additions/scatter"
        cls.first = json.loads((folder / "first.json").read_text())
        cls.current = json.loads((folder / "results.json").read_text())

    def test_paired_cost(self):
        self.assertEqual(self.first["two_lane_baseline"], self.current["two_lane_baseline"])
        for (n, w), original, final in zip(SHAPES, self.first["cases"], self.current["cases"], strict=True):
            self.assertEqual(final["params"], {"N": n, "W": w})
            self.assertEqual(trace(n, w)[1], final["counts"])
            self.assertEqual(original["counts"], final["counts"])
            self.assertEqual(set(final["costs"]), {"v", "sv", "rtlil", "gates"})
            for fmt, cost in final["costs"].items():
                old = original["costs"][fmt]
                self.assertEqual(cost["flops"], 2*n*(w+1))
                self.assertEqual(cost, dict(old, combinational=old["combinational"]-2*n))
            if n == 2:
                for key in ("counts", "costs"):
                    self.assertEqual(final[key], self.current["two_lane_baseline"][key])

    def test_first_differences(self):
        self.assertEqual(self.first["faults"], self.current["faults"])
        for name, cycle, phase, pin in (
                ("partial_group", 2, "after", "group_valid"),
                ("repeat_copy", 8, "after", "available"),
                ("lose_copy", 8, "before", "group_ready"),
                ("no_replace", 20, "before", "group_ready"),
                ("lane_swap", 6, "after", "group_data")):
            fault = self.current["faults"][name]
            self.assertEqual((fault["cycle"], fault["phase"]), (cycle, phase))
            self.assertNotEqual(fault["pins"][pin]["expected"], fault["pins"][pin]["observed"])
