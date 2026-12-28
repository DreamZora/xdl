"""Check the archived failures even on machines without the pinned STA installation."""
from collections import Counter
import json
from pathlib import Path
import unittest

from experiments.sta_probe.ihp.check import CASES


def lost(a, b):
    return [f"{a}/Q {b}/D {kind}" for kind in ("max", "min")]


class PhysicalFaults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads(Path(__file__).with_name("results.json").read_bytes())
        cls.related = cls.record["related"]
        cls.reviewed = cls.record["reviewed"]

    def test_three_views(self):
        models = {name: sha for name, sha, *_ in CASES}
        self.assertEqual(self.record["libs"], models)
        self.assertEqual(self.record["sta"], "2.0.17")
        self.assertEqual(self.related["mapped"], self.reviewed["mapped"])
        self.assertNotEqual(self.related["sdc"], self.reviewed["sdc"])
        for group in (self.related, self.reviewed):
            self.assertEqual(group["views"].keys(), models.keys())
            for view in group["views"].values():
                self.assertEqual(view["faults"].keys(), group["changes"].keys())
                for evidence in [view["control"], *view["faults"].values()]:
                    self.assertEqual(evidence["violations"], 0)
                    self.assertEqual(evidence["measured"] + len(evidence["missing"]), 124)

    def test_wrong_endpoints(self):
        first, second, reverse = lost("g61", "g58"), lost("g58", "g57"), lost("g62", "g60")
        altered = self.reviewed["changes"]["same_count"]
        self.assertEqual(altered["removed"], self.related["changes"]["first"]["added"])
        self.assertEqual(altered["added"], self.related["changes"]["second"]["added"])
        self.assertEqual(altered["diagnostic"], "E_COVERAGE")
        for corner, view in self.related["views"].items():
            self.assertEqual(view["control"]["missing"], [])
            for case, row in view["faults"].items():
                self.assertEqual(row["missing"], {"first": first, "second": second}.get(case, []))
            async_view = self.reviewed["views"][corner]
            self.assertEqual(async_view["control"]["missing"], first + reverse)
            self.assertEqual(async_view["faults"]["same_count"]["missing"], second + reverse)

    def test_effective_constraints(self):
        edits = self.related["changes"]
        self.assertEqual(Counter(x["diagnostic"] for x in edits.values()),
                         dict(E_COVERAGE=2, E_CLOCK=1, E_DELAY=3, E_SDC=9))
        self.assertIn("0.099999994040", edits["sub_slew"]["removed"][0])
        self.assertIn("0.050000000745", edits["sub_load"]["removed"][0])
        for view in self.related["views"].values():
            self.assertEqual(view["same_effective_value"], {
                "load": "set_load 0.050000000001 [get_ports ready]",
                "slew": "set_input_transition 0.100000000001 [get_ports take]",
            })
        for name, value in (("fine_slew", "0.100010"), ("fine_load", "0.050010"),
                            ("unit_slew", "0.100001"), ("unit_load", "0.050001"),
                            ("sub_slew", "0.100000098348"), ("sub_load", "0.050000101328")):
            self.assertEqual(edits[name]["diagnostic"], "E_SDC")
            self.assertIn(value, edits[name]["added"][0])
            for view in self.related["views"].values():
                self.assertGreater(view["faults"][name]["changed_paths"], 0)
