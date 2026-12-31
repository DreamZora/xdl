"""Offline consistency checks for the archived public workload."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from unittest import TestCase

from ..legacy_release import source as v1_source
from ..round3.scaling.oracle import FAULTS
from .__main__ import COUNT_FAULT, TARGETS, edit


class Archive(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = json.loads(Path(__file__).with_name("results.json").read_text())["designs"]

    def test_inputs_and_execution(self):
        faults = {key: FAULTS[key] for key in ("unsigned", "upward", "truncate")}
        faults["wrong_priority"] = COUNT_FAULT
        normal = {"strip4": 2807, "strip5": 2807, "counter": 305}
        self.assertEqual(set(self.cases), {*normal, *faults, "fixed", "quant"})
        for name, case in self.cases.items():
            for path, digest in case["inputs"].items():
                data = v1_source(path).read_text()
                if name in faults:
                    data = edit(data, *faults[name][:2])
                self.assertEqual(sha256(data.encode()).hexdigest(), digest)
            self.assertEqual(set(case["sha256"]), {"ir", *TARGETS})
            if name in {"fixed", "quant"}:
                self.assertNotIn("hardware", case)
                continue
            self.assertEqual(set(case["hardware"]), set(TARGETS))
            if name in normal:
                self.assertEqual(case["samples"], normal[name])
                self.assertIsNone(case["first"])
            else:
                n, key, want, got = faults[name][2]
                edge, stage, output, expected, actual = case["first"]
                self.assertEqual((edge, stage, output, int(expected, 2), int(actual, 2)),
                                 (n, "after", key, want, got))
                self.assertEqual(case["samples"], n)

    def test_conclusions(self):
        counts = Counter()
        for case in self.cases.values():
            for result in case["reports"].values():
                status = result["status"]
                counts[status] += 1
                if status == "unknown":
                    self.assertNotIn("bound", result)
                    self.assertTrue(result["reason"])
                    continue
                self.assertEqual(result["checked"], result["points"])
                self.assertGreater(result["checked"], 0)
                if status == "safe":
                    self.assertEqual(result["overflows"], 0)
                    self.assertNotIn("witness", result)
                else:
                    witness = result["witness"]
                    self.assertEqual(set(witness["inputs"]), set(result["domains"]))
                    self.assertEqual(result["intentional_wrap"], status == "intentional_wrap")
        self.assertEqual(counts, dict(safe=13, counterexample=13, intentional_wrap=2, unknown=2))
        for width in (4, 5):
            result = self.cases[f"strip{width}"]["reports"]
            self.assertEqual(result["rounded"]["bound"], [-128, 128])
            self.assertEqual(result["n"]["bound"], [-510, 510])
            self.assertEqual(result["tail"]["witness"]["inputs"], {"phase_q": 9, "sample": 127})
            self.assertEqual(result["tail"]["round_even"]["max_encoded_abs_error"], [1022, 4])
        r = self.cases["fixed"]["reports"]
        self.assertEqual(r["nearest"]["witness"]["inputs"], {"wide": 65472})
        self.assertEqual(r["mac"]["bound"], [-383, 384])
