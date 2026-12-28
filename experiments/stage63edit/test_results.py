"""Offline audit of packet identity, edit scope, timing equivalence and fault coverage."""
from fractions import Fraction
import json
import unittest

from . import HERE, ORDER, SCENARIOS
from .grade import CORNERS, expected, scope, submission


class Edits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads((HERE/"results.json").read_text())
        cls.baseline = json.loads((HERE/"templates.json").read_text())

    def test_paired_timing(self):
        for key in ("compiler", "package"):
            self.assertEqual(self.archive[key], self.baseline[key])
        controls = self.baseline["templates"]
        self.assertEqual(controls["scenario"], controls["timing"])
        records = self.archive["answers"]
        self.assertEqual(records.keys(), set(ORDER))
        for task in ("a", "b"):
            first = records[task+"-scenario"]["checks"]
            other = records[task+"-timing"]["checks"]
            self.assertEqual(first, other)
            self.assertEqual(first.keys(), set(SCENARIOS))
            for scenario, row in first.items():
                original = controls["scenario"][scenario]
                self.assertEqual(row["cells"], original["cells"])
                self.assertEqual(sum(row["cells"].values()), 41)
                self.assertEqual(row["cells"]["sg13g2_dfrbpq_1"], 12)
                self.assertEqual(row["views"].keys(), set(CORNERS))
                for corner in CORNERS:
                    self.assertNotEqual(row["views"][corner], original["views"][corner])
                self.assertEqual(row["reset_checks"], 24)
                self.assertEqual(row["observed"]+row["waived"], 124)
                self.assertEqual(row["waived"], 4 if scenario == "reviewed.toml" else 0)
                wanted = expected(task+"-scenario", False)
                self.assertEqual(row["ports"].keys(), wanted.keys())
                for name, (clk, lo, hi) in wanted.items():
                    port = row["ports"][name]
                    self.assertEqual(port["clock"], clk)
                    self.assertEqual(Fraction(port["min"])*1000, lo)
                    self.assertEqual(Fraction(port["max"])*1000, hi)

    def test_submissions_and_faults(self):
        for key, lines in zip(ORDER, (8, 4, 9, 2), strict=True):
            with self.subTest(key=key):
                path = HERE/"answers"/key/"first"
                scope(key, path, False)
                answer = self.archive["answers"][key]
                self.assertTrue(answer["passed"])
                self.assertEqual(list(answer["attempts"]), ["first"])
                record = submission(key, path)
                self.assertEqual(record | {"public": {"exit": 0, "diagnostic": ""}},
                                 answer["attempts"]["first"])
                self.assertEqual(record["extra"], [])
                self.assertTrue(record["within_budget"])
                for op in ("added", "deleted"):
                    self.assertEqual(sum(c[op] for c in record["edits"].values()), lines)
                errors = answer["faults"]
                native = key.endswith("timing")
                self.assertEqual(errors["clock"], "E_TIMING_TARGET" if native else "E_RESET")
                self.assertEqual(errors["stale"], "wrong physical delay")
                self.assertEqual(errors["duplicate" if native else "missing"], "E_BUDGET")
                self.assertIn("E_RESET", errors["formal"])
