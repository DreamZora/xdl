"""Offline checks. The full command additionally replays the archived replies."""
import unittest

from xumi_tools.coverage import decode
from . import CELL, INPUTS, REQUEST, fingerprint, model
from .__main__ import RESULTS, compilers
from .cases import schedule
from .verify import DIFF, check_error, first_difference


class Regression(unittest.TestCase):
    def setUp(self):
        self.report = decode(RESULTS.read_bytes())

    def test_history_and_invalidation(self):
        self.assertEqual(self.report["compilers"], compilers())
        inputs = [(s.name, s.request, s.files) for s in schedule()]
        self.assertEqual(self.report["inputs"], fingerprint(inputs))
        self.assertEqual(len(self.report["history"]), 43)
        for step, saved in zip(schedule(), self.report["history"], strict=True):
            self.assertEqual((step.name, step.design), (saved["name"], saved["design"]))
            if step.rebuilt is None:
                error = self.report["errors"][step.design]
                self.assertEqual(saved["code"], error["issue"]["code"])
                check_error(step.design, error["issue"], error["prefix"])
            else:
                self.assertEqual(saved["rebuilt"], step.rebuilt)
                self.assertIs(saved["plan_reused"], not step.rebuilt)
                self.assertIs(saved["timing_rebound"], bool(step.rebuilt or step.rebind))

    def test_samples_and_first_difference(self):
        for step, saved in zip(schedule(), self.report["history"], strict=True):
            if step.rebuilt is None:
                continue
            rows = model(step.design)
            raw = step.check == "raw"
            end = dict(samples=len(INPUTS), status="ok", checked=0 if raw else len(INPUTS),
                       engine="interpreter")
            if raw:
                self.assertEqual(first_difference(rows), DIFF[step.design])
                self.assertEqual(saved["difference"], list(DIFF[step.design]))
            target = saved if raw else self.report["outputs"][step.design]
            self.assertEqual(target["trace"], fingerprint(rows + [end]))

    def test_changed_artifacts(self):
        outputs = self.report["outputs"]
        all_kinds = set(REQUEST["emit"])
        rtl = {"ir", "map", "sv", "v"}
        for key, kinds in {
            "image": rtl, "leaf": rtl | {"source-graph"}, "straight": rtl | {"source-graph"},
            "period": {"map", "timing"}, "port": all_kinds, "clock": all_kinds,
            "shifted": all_kinds - {"signature"}, "moved": all_kinds - {"signature"},
        }.items():
            actual = outputs[key]["artifacts"]
            self.assertEqual(actual.keys(), all_kinds)
            self.assertEqual({k for k in actual if actual[k] != outputs["base"]["artifacts"][k]}, kinds)

    def test_reject_stale_path_or_error_prefix(self):
        for key, stale, original in (("moved_loop", "Top.first", "Top.driver"),
                                     ("shifted_loop", CELL + ":4:25", CELL + ":6:25")):
            issue = self.report["errors"][key]["issue"]
            issue["message"] = issue["message"].replace(original, stale)
            with self.assertRaises(ValueError):
                check_error(key, issue, None)
        for key in DIFF:
            error = self.report["errors"][key]
            with self.assertRaises(ValueError):
                check_error(key, error["issue"], error["prefix"][:-1])

    def test_reverse_lock_and_restore(self):
        locks = self.report["locks"]
        self.assertEqual(len({locks["base"], locks["leaf"]["lock"], locks["image"]["lock"]}), 3)
        for key, path in (("leaf", ["imports", CELL]), ("image", ["images", "CODE"])):
            row = locks[key]
            self.assertEqual(row["changed"], [*path, "sha256"])
            self.assertEqual(row["restored"], locks["base"])
            self.assertEqual([row["forward"], row["update_error"], row["reverse"]],
                             ["E_LOCK", "E_MISMATCH", "E_LOCK"])
