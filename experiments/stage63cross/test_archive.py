"""Offline checks for independently measured logical and physical results."""
from hashlib import sha256
import json
import unittest

from ..mac.__main__ import interface
from ..mac.oracle import INPUTS, OUTPUTS, chain
from ..stage6a.oracle import vectors_text
from . import HERE, edits, sta
from .__main__ import inputs


class MacReset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads((HERE/"results.json").read_bytes())

    def test_inputs_and_behavior(self):
        self.assertEqual(self.archive["inputs"], inputs())
        self.assertEqual(self.archive["models"], sta.LIBRARIES)
        self.assertEqual(len(set(self.archive["compilers"].values())), 3)
        case = interface("Mac2", INPUTS, OUTPUTS, chain())
        reference = sha256(vectors_text(case).encode()).hexdigest()
        data = self.archive["logic"]
        self.assertEqual(set(data), {"scene", "input", "candidate"})
        for row in data.values():
            self.assertEqual(row, data["scene"])
            self.assertEqual((row["cycles"], row["resets"]), (4096, 17))
            self.assertEqual(row["stimulus"], reference)
            self.assertEqual(row["faults"], dict(
                clear="sample 1 phase=after signal=weight0 expected=0 actual=1",
                bypass="sample 2 phase=after signal=act1 expected=0 actual=3"))
            self.assertEqual(set(row["outputs"]), set(edits.FORMATS))
            self.assertEqual(len(set(row["outputs"].values())), 4)

    def test_warm_and_cold(self):
        evidence = self.archive["edits"]
        self.assertEqual(evidence["old_input"]["code"], "E_TIMING_TARGET")
        self.assertEqual(evidence["uncovered"], ["clear"])
        self.assertEqual(evidence["moved_input"]["port"], "rst")
        self.assertFalse(evidence["moved_input"].get("reset"))
        steps = evidence["steps"]
        self.assertEqual(len(steps), 14)
        for event in ("empty", "data", "moved", "wrong_edge", "conflict"):
            diag = steps[event]
            expected = "E_TIMING_CONFLICT" if event == "conflict" else "E_TIMING_TARGET"
            self.assertEqual(diag["code"], expected)
            self.assertEqual((diag["primary"]["file"], diag["primary"]["line"]), ("reset.xdlt", 2))
        self.assertEqual(steps["candidate"]["rebuilt"], ["Mul8", "Mac1", "Mac2"])
        for event in ("inline", "restore"):
            self.assertEqual(steps[event]["rebuilt"], ["Mac2"])
        for event in ("same", "setup", "hold", "duplicate", "rollback", "recovered"):
            self.assertFalse(steps[event]["rebuilt"])
            self.assertEqual(steps[event]["rebound"], event in ("setup", "hold", "duplicate"))
        self.assertEqual(steps["duplicate"]["sources"], ["Mac2.xdl", "reset.xdlt"])
        self.assertEqual(steps["hold"]["min_ns"], "-10")
        self.assertEqual(steps["setup"]["max_ns"], "21")

    def test_observed_and_violated_reset_paths(self):
        groups = self.archive["sta"]
        self.assertEqual(set(groups), {"scene", "input", "candidate", "hold", "setup"})
        base = groups["scene"]
        mapping = base["mapping"]
        self.assertEqual(mapping["cells"]["sg13g2_dfrbpq_1"], 96)
        self.assertEqual(sum(mapping["cells"].values()), 1320)
        self.assertEqual((mapping["observed_pairs"], mapping["total_pairs"]), (96, 2224))
        self.assertEqual(groups["input"], base)
        self.assertEqual({k: v for k, v in groups["candidate"].items() if k != "cut"}, base)
        self.assertRegex(groups["candidate"]["cut"], r"^E_COVERAGE: .*: rst -> g\d+/D min waived=False$")
        for name, group in groups.items():
            self.assertEqual(group["mapping"], mapping)
            self.assertEqual(group["views"].keys(), sta.LIBRARIES.keys())
            fail = {"setup": {"max": 96}, "hold": {"min": 96}}.get(name, {})
            for corner, row in group["views"].items():
                self.assertEqual(row["checks"], 192)
                self.assertEqual(row["violations"], fail)
                for mode in ("min", "max"):
                    self.assertEqual(float(row["slack_ns"][mode]) < 0, mode in fail)
                    if mode not in fail:
                        self.assertEqual(row["slack_ns"][mode], base["views"][corner]["slack_ns"][mode])
