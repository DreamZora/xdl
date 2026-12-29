"""Offline corruption, order and threshold checks for stage 88d."""
from copy import deepcopy
import unittest

from ..stage74 import digest
from ..stage82delivery import read
from ..stage88release import TRIAL
from . import HERE
from .review import inspect, peaks, probes, validate


class Archive(unittest.TestCase):
    root = HERE / "results"

    @classmethod
    def setUpClass(cls):
        cls.controls = read(cls.root / "controls.json.gz")
        cls.token = digest(cls.root / "controls.json.gz")
        cls.raw = read(cls.root / "series/rss.json.gz")

    def test_recompute(self):
        summary = inspect(self.root)
        self.assertEqual(summary["count"], 378)
        self.assertEqual(len(summary["probe"]), 6)
        self.assertEqual(sum(r["samples"] for r in summary["probe"].values()), 540)

    def test_controls(self):
        for case in ("program", "patch", "source", "input", "reply", "artifact"):
            copy = deepcopy(self.controls)
            system = copy["systems"]["r8"]
            if case == "program":
                copy["build"]["programs"]["B"] = TRIAL
            elif case == "patch":
                copy["build"]["patch"] = copy["build"]["verifier"]
            elif case == "source":
                copy["build"]["sources"]["B"] = copy["build"]["sources"]["A"]
            elif case == "input":
                system["args"].append("--no-source-comments")
            elif case == "reply":
                system["replies"]["netmap"]["both"][2] += " "
            else:
                system["files"]["netmap"]["bytes"] -= 1
            with self.subTest(case=case), self.assertRaises(ValueError):
                validate(copy)

    def test_probe_order_output_and_identity(self):
        for case in ("order", "output", "program", "rss"):
            raw = read(self.root / "probe.json.gz")
            item = raw["B"]["cases"]["r6c"]
            if case == "order":
                item["samples"].reverse()
            elif case == "program":
                raw["B"]["program"] = self.controls["build"]["programs"]["B"]
            elif case == "rss":
                item["samples"][0][1] = True
            else:
                item["output"]["bytes"] -= 1
            with self.subTest(case=case), self.assertRaises(ValueError):
                probes(raw, self.controls["systems"])

    def test_occurrences(self):
        for case in ("order", "cpu", "value", "missing", "reply"):
            data = deepcopy(self.raw)
            row = data["runs"]["n4b/netmap"][0]
            if case == "order":
                row["order"] = "RAB"
            elif case == "cpu":
                data["cpu"] += 1
            elif case == "value":
                row["values"]["B"]["gates"] = True
            elif case == "missing":
                del row["values"]["B"]["tables"]
            else:
                data["controls"] = "other"
            with self.subTest(case=case), self.assertRaises(ValueError):
                peaks(data, self.token)

    def test_generation_against_lower_reference_and_large_outlier(self):
        data = deepcopy(self.raw)
        rows = data["runs"]["r8/netmap"]
        for row in rows:
            for role, value in zip("ABR", [1010, 800, 1000]):
                row["values"][role]["netmap"] = value
        self.assertNotIn("r8/netmap/netmap target", peaks(data, self.token)["stops"])
        rows[-1]["values"]["B"]["netmap"] += 1
        self.assertIn("r8/netmap/netmap target", peaks(data, self.token)["stops"])

    def test_delivery_includes_verify_but_excludes_corrupt_output(self):
        data = deepcopy(self.raw)
        rows = data["runs"]["r6c/netmap"]
        for row in rows:
            for key, values in row["values"].items():
                for phase in values:
                    values[phase] = 10 if key != "B" else 5
        trial = rows[0]["values"]["B"]
        trial.update(verify=8, reordered=7, tables=6)
        trial["broken-gates"] = 11
        report = peaks(data, self.token)
        self.assertEqual(report["peak_kib"]["r6c/netmap/delivery"]["B"], 8)
        self.assertNotIn("r6c/netmap/broken-gates regression", report["stops"])
        trial["broken-gates"] += 1
        self.assertIn("r6c/netmap/broken-gates regression", peaks(data, self.token)["stops"])
