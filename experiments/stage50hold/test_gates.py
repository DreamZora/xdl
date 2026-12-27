"""Stage 51 rechecks the original 50c oracle with no new held-out tasks."""
from copy import deepcopy
import json
import unittest

from . import HERE
from .gates import ARCHIVE, expand, inspect


class GateChanges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous = json.loads((HERE / "results.json").read_bytes())
        cls.patch = json.loads(ARCHIVE.read_bytes())
        cls.current = expand(cls.previous, cls.patch)

    def test_only_product_gates_changed(self):
        self.assertEqual(self.patch, inspect(self.previous, self.current))
        self.assertEqual(len(self.patch["native"]), 35)
        prior, current = self.previous["cases"], self.current["cases"]
        self.assertEqual([k for k in self.patch["native"] if prior[k] == current[k]],
                         ["Ledger_A1_B4/native/adjust"])
        for size, expected in {
            "A1_B4": (69, 9, 19), "A3_B2": (87, 9, 20),
            "A5_B7": (351, 16, 41), "A10_B6": (574, 20, 53), "A13_B9": (1116, 26, 71)
        }.items():
            gate = current[f"Ledger_{size}/native/clean"]["outputs"]["gates"]
            self.assertEqual((gate["combinational"], gate["depth"], gate["flops"]), expected)

    def test_missing_outputs_and_stale_reports_rejected(self):
        for issue in ("omit", "library", "other", "trace", "state", "map"):
            altered = deepcopy(self.current)
            cases = altered["cases"]
            key = "Ledger_A13_B9/native/clean"
            item = cases[key]
            if issue == "omit":
                del cases[key]
            elif issue == "library":
                cases[key.replace("native", "ordinary")]["outputs"]["gates"]["depth"] += 1
            elif issue == "other":
                item["outputs"]["sv"]["sha256"] = "0"*64
            elif issue == "trace":
                item["engines"]["orc"]["trace"] = "0"*64
            elif issue == "state":
                item["outputs"]["gates"]["flops"] += 1
            elif issue == "map":
                item["netmap"] = self.previous["cases"][key]["netmap"]
            with self.subTest(issue=issue), self.assertRaises(ValueError):
                inspect(self.previous, altered)
