"""Known regressions must keep failing in the *specified* way."""
from copy import deepcopy
from itertools import product
import unittest

from .errors import expected, validate


class ExposureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = expected()
        validate(cls.report)

    def test_both_read_probes(self):
        views = self.report["F31"]["default"]
        self.assertEqual(len(views), 8)
        self.assertEqual(sum(v["cycles"] for v in views.values()), 1704)
        for edge, writes, depth in product(("rising", "falling"), ("mask", "whole"), (3, 4)):
            case = views[f"{edge}-{writes}-4x{depth}"]
            self.assertEqual((case["entry"], case["step"]), ("2.8.6", "OPT_DFF"))
            self.assertEqual(case["first"], {k: [depth+3, "after", "xxxx", "1111"]
                                             for k in ("re-x", "re-z")})

    def test_missing_driver_and_independent_replay(self):
        f39 = self.report["F39"]
        self.assertEqual(list(f39["replayed"].values()), [196702]*8)
        self.assertEqual(f39["protected"]["zero"], "rejected_before_simulation")
        self.assertEqual(f39["protected"]["signed_first"]["event"], 26)
        for m, d, tool in product((1, 2), (2, 3), ("stock", "updated")):
            unsafe = f39["unsafe"][f"m{m}d{d}"][tool]
            self.assertEqual(unsafe["undriven_history"], [16*(d-1), 16*d-1])
            self.assertTrue(unsafe["zero"])
            self.assertEqual(unsafe["mismatches"], 195122)
            want = "1ee1" if m == 1 else "ffe1"
            self.assertEqual(unsafe["first"], f"DIFF {7+d} after {want} 0000")

    def test_wiring_and_values_are_independent(self):
        swapped = self.report["pipe"]["rerouted"]
        self.assertEqual(swapped["mismatches"], 0)
        self.assertEqual(len(swapped["pins"]["mismatches"]), 4)
        self.assertEqual(swapped["status"], "failed")
        for port in ("MASK", "WADDR"):
            changed = self.report["ram"][port]
            self.assertEqual(changed["pins"]["status"], "passed")
            self.assertEqual(changed["first"]["event"], 785)
            self.assertEqual(changed["status"], "failed")

    def test_refuse_omissions_and_false_passes(self):
        for mutate in (
                lambda r: r["F31"]["default"].pop("falling-whole-4x3"),
                lambda r: r["F39"]["unsafe"]["m1d3"].pop("updated"),
                lambda r: r["pipe"]["rerouted"].update(status="passed"),
                lambda r: r["ram"]["RADDR"].update(mismatches=0),
                lambda r: r["reports"].pop("60"),
                lambda r: r["tools"].pop("model")):
            report = deepcopy(self.report)
            mutate(report)
            with self.assertRaises(ValueError):
                validate(report)
