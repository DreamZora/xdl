"""Verify the published comparison and exercise archive rejection paths."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
import unittest

from .report import validate
from .support import match

TRIAL = Path(__file__).parent / "trial"


def read(name):
    return json.loads(gzip.decompress((TRIAL / (name+".json.gz")).read_bytes()))


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read("runs")
        cls.evidence = read("support")

    def test_traces_and_outputs(self):
        from ..stage7d.measure import digest
        table = json.loads((TRIAL / "summary.json").read_bytes())
        self.assertEqual(table["digest"], digest(TRIAL / "runs.json.gz"))
        self.assertEqual(validate(self.data), table["cases"])
        match(self.data["tools"], self.evidence["reports"], self.evidence["maps"])
        for label in ("base", "test"):
            full = self.evidence["reports"][label]
            for name, row in self.data["cases"].items():
                self.assertEqual(full["probe"]["cases"][name]["sha256"], row["input"]["trace"])

    def test_missing_rtl_or_bad_digest(self):
        cases = deepcopy(self.data["cases"])
        cases["counter"]["files"].pop("gates")
        with self.assertRaises(ValueError):
            validate(dict(self.data, cases=cases))
        cases = deepcopy(self.data["cases"])
        cases["ram"]["files"]["rtlil"]["sha256"] = ""
        with self.assertRaises(ValueError):
            validate(dict(self.data, cases=cases))

    def test_wrong_program_version(self):
        reports = deepcopy(self.evidence["reports"])
        reports["test"]["area"]["tools"]["xdl"]["version"] = "xdl different"
        with self.assertRaises(ValueError):
            match(self.data["tools"], reports, self.evidence["maps"])

    def test_mismatched_corner_or_map(self):
        reports, maps = self.evidence["reports"], self.evidence["maps"]
        partial = deepcopy(reports)
        partial["test"]["area"]["modes"] = {}
        with self.assertRaises(ValueError):
            match(self.data["tools"], partial, maps)
        bad = deepcopy(maps)
        bad["cases"]["stale"]["outcome"]["code"] = 0
        with self.assertRaises(ValueError):
            match(self.data["tools"], reports, bad)
