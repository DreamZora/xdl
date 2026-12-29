"""Guard the distinction between exports, actual callers, evidence and commitments."""
from collections import Counter
import json
import unittest

from . import REPORT, STANDARD, digest, encode, inventory, review


class Audit(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(REPORT.read_bytes())
        self.grouped = self.data["views"]["grouped"]["calls"]

    def test_grouped_and_trial_only(self):
        summary = review(self.data)
        self.assertEqual((summary["trial_only"], summary["trial_only_checks"]), (42, 22799))
        self.assertEqual((summary["stable_points"], summary["stable_checks"]), (20, 178))
        self.assertEqual((summary["example_files"], summary["experimental_referenced"]), (20, 16))
        old = inventory()
        self.assertEqual(Counter(old[k]["timing"] for k in self.grouped.keys() - STANDARD),
                         {"C": 23, "S": 15, "A": 3, "L": 1})
        self.assertEqual({k for k, v in self.grouped.items() if v["changed_since_1_0_0"]},
                         {"std.coding.XMux", "std.coding.XOneHotDecode"})

    def test_oracles_reproduce_each_grouped_probe(self):
        from .probes import EVENTS, defaults
        probes = defaults()
        for key, row in self.grouped.items():
            name = key.split(".")[-1]
            self.assertEqual(row["events"], name in EVENTS)
            self.assertEqual((row["checks"], row["probe_sha256"]),
                             (len(probes[name]), digest(encode(probes[name]))), key)

    def test_alias_cannot_switch_implementation(self):
        calls = self.data["views"]["trial"]["calls"]
        calls["trial.XStored"]["source"] = calls["trial.XFifo"]["source"]
        with self.assertRaisesRegex(ValueError, "trial.XStored"):
            review(self.data)

    def test_omitted_parameter(self):
        self.data["promises"]["XExtend"].pop()
        with self.assertRaisesRegex(ValueError, "XExtend"):
            review(self.data)

    def test_ambiguous_root_is_not_a_success(self):
        self.grouped["std.flow.XCutReady"]["mixed_roots"] = "ok"
        with self.assertRaisesRegex(ValueError, "XCutReady"):
            review(self.data)

    def test_unsupported_promotion(self):
        self.data["views"]["standard"]["calls"]["std.bits.XMaskMerge"] = self.grouped["std.bits.XMaskMerge"]
        with self.assertRaisesRegex(ValueError, "stable scope"):
            review(self.data)

    def test_missing_evidence(self):
        self.grouped["std.memory.XMaskedReadOld"]["checks"] = 0
        with self.assertRaisesRegex(ValueError, "XMaskedReadOld"):
            review(self.data)
