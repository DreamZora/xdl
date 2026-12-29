"""Offline integrity and paired-fault checks. Run the package to invoke XDL."""
import json
import unittest

from .archive import HERE, ROLES, digest, material, verify
from .faults import EDITS, first_fault, mutate
from .__main__ import coverage, rows


class Edit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((HERE / "results.json").read_text())
        cls.new = json.loads((HERE / "replacement.json").read_text())

    def test_answers_and_disclosed_failures(self):
        self.assertEqual(verify(), self.record["archive"])
        for role in ROLES:
            self.assertIn(b"E_NAME:", material(role, "first.log"))
            self.assertEqual(self.record["archive"][role]["seconds"], 51)
            self.assertEqual(self.record["replay"][role]["compilation_log_matches"],
                             {"first": True, "second": True, "final": True})
        self.assertEqual(len(self.record["replay"]["usinglib"]["notices"]), 1)
        self.assertIn(b"unknown field", material("usinglib", "probe.log"))

    def test_each_first_fault(self):
        cases = rows()
        self.assertEqual(coverage(cases), self.record["coverage"])
        for role in ROLES:
            report = self.record["replay"][role]["first_faults"]
            source = material(role, "final.xdl").decode()
            self.assertEqual(set(report), set(EDITS))
            for key, result in report.items():
                self.assertNotEqual(source, mutate(source, role, key))
                predicted = first_fault(cases, key)
                pin = result["pin"]
                self.assertEqual(result["sample"], predicted["sample"])
                self.assertNotEqual(result["expected"], result["actual"])
                for phase in ["expected", "actual"]:
                    self.assertEqual(result[phase], predicted[phase][pin])

    def test_replacement_keeps_same_answer_and_coverage(self):
        self.assertTrue(self.record["frozen_library"])
        self.assertFalse(self.new["frozen_library"])
        self.assertEqual(self.record["archive"], self.new["archive"])
        self.assertEqual(self.record["coverage"], self.new["coverage"])
        revised = HERE.parent / "mask/optimization/std/XMaskMerge.xdl"
        self.assertEqual(self.new["modules"],
                         dict(self.record["modules"], XMaskMerge=digest(revised.read_bytes())))
        self.assertNotEqual(self.new["modules"], self.record["modules"])
        for field in ["first_faults", "trace"]:
            for report in (self.record, self.new):
                for role in ROLES:
                    self.assertEqual(report["replay"][role][field],
                                     self.record["replay"]["manual"][field])

    def test_both_replacements_preserve_the_boundary(self):
        upgrade = json.loads((HERE / "upgrade.json").read_text())
        delay = HERE.parent / "delay/optimization/std/XDelay.xdl"
        combined = dict(self.new["modules"], XDelay=digest(delay.read_bytes()))
        self.assertNotEqual(combined, self.new["modules"])
        self.assertEqual(upgrade["frozen"]["modules"], self.record["modules"])
        self.assertEqual(upgrade["mask"]["modules"], self.new["modules"])
        self.assertEqual(upgrade["combined"]["modules"], combined)
        original = self.record["replay"]["usinglib"]
        for variant, record in upgrade.items():
            self.assertEqual(record["stages"], 33)
            self.assertEqual(record["shifted"], 33 if variant == "combined" else 44)
            self.assertEqual(record["interface"], upgrade["frozen"]["interface"])
            for field in ("trace", "notices"):
                self.assertEqual(record[field], original[field])
            self.assertEqual(record["first_faults"], {
                k: failure["sample"] for k, failure in original["first_faults"].items()
            })
