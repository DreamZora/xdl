"""Offline evidence checks for the compact verifier."""
from copy import deepcopy
import unittest

from ..stage74 import digest
from ..stage82delivery import read
from . import HERE, PROGRAMS
from .review import inspect, peaks, probes, rows, validate


class Archive(unittest.TestCase):
    root = HERE / "results"

    @classmethod
    def setUpClass(cls):
        cls.controls = read(cls.root / "controls.json.gz")
        cls.token = digest(cls.root / "controls.json.gz")
        cls.rss = read(cls.root / "series/rss.json.gz")

    def test_replay(self):
        result = inspect(self.root)
        self.assertEqual(result["count"], 378)
        self.assertEqual(result["shapes"], dict(valid=7, invalid=84))
        self.assertEqual(len(result["probe"]), 18)
        self.assertEqual(sum(v["samples"] for v in result["probe"].values()), 1770)

    def test_changed_program_and_first_error(self):
        for label in ("program", "artifact", "first"):
            report = deepcopy(self.controls)
            if label == "program":
                report["build"]["programs"]["B"] = PROGRAMS["A"]
            elif label == "artifact":
                report["systems"]["n4b"]["files"]["netmap"]["bytes"] += 1
            else:
                report["systems"]["r6c"]["replies"]["netmap"]["both"][2] += "."
            with self.subTest(label=label), self.assertRaises(ValueError):
                validate(report)

    def test_wrong_ram_source(self):
        tree = read(self.root / "seed.json.gz")
        report = read(self.root / "rows.json.gz")
        report["source"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "wrong RAM source"):
            rows(report, tree)

    def test_external_array_not_a_compact_row(self):
        tree = read(self.root / "seed.json.gz")
        report = read(self.root / "rows.json.gz")
        report["rows"]["rtlil/wires/packed"]["reply"] = report["rows"]["valid"]["reply"]
        with self.assertRaisesRegex(ValueError, "wrong first error"):
            rows(report, tree)

    def test_duplicate_location(self):
        tree = read(self.root / "seed.json.gz")
        report = read(self.root / "rows.json.gz")
        report["rows"]["gates/cells/source-duplicate"]["reply"][2] += " at line 2"
        with self.assertRaisesRegex(ValueError, "offset"):
            rows(report, tree)

    def test_probe_stages(self):
        for label in ("stage", "value", "reply", "program"):
            report = read(self.root / "probe.json.gz")
            item = report["B"]["cases"]["r8/tables"]
            if label == "stage":
                item["samples"].pop(2)
            elif label == "value":
                item["samples"][0][1] = True
            elif label == "reply":
                item["reply"][0] = 0
            else:
                report["B"]["program"] = PROGRAMS["B"]
            with self.subTest(label=label), self.assertRaises(ValueError):
                probes(report, self.controls["systems"])

    def test_prior_controls_and_sample_order(self):
        for label in ("inputs", "order", "sample"):
            rss = deepcopy(self.rss)
            first = rss["runs"]["r8/netmap"][0]
            if label == "inputs":
                rss["controls"] = "older"
            elif label == "order":
                first["order"] = "BRA"
            else:
                del first["values"]["B"]["reordered"]
            with self.subTest(label=label), self.assertRaises(ValueError):
                peaks(rss, self.token)

    def test_delivery_and_verification_have_distinct_targets(self):
        rss = deepcopy(self.rss)
        series = rss["runs"]["n4b/netmap"]
        for entry in series:
            for role, amounts in entry["values"].items():
                for key in amounts:
                    amounts[key] = {"A": 100, "R": 110, "B": 80}[role]
        current = series[-1]["values"]["B"]
        current["netmap"] += 1
        stop = peaks(rss, self.token)["stops"]
        self.assertIn("n4b/netmap/delivery target", stop)
        self.assertNotIn("n4b/netmap/netmap target", stop)
        self.assertNotIn("n4b/netmap/verify target", stop)
        current["netmap"] -= 1
        current["tables"] += 1
        stop = peaks(rss, self.token)["stops"]
        self.assertNotIn("n4b/netmap/delivery target", stop)
        self.assertIn("n4b/netmap/tables target", stop)
