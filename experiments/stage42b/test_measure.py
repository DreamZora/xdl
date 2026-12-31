"""Check every cold/hot pair and the order of each trial."""
from collections import Counter
import csv
import json
import unittest

from xumi_tools.project import digest

from . import EVIDENCE, HERE
from .measure import ROUNDS, summarize
from .project import Catalog


class Measurements(unittest.TestCase):
    def test_paired_edits(self):
        report = json.loads((HERE / "report.json").read_bytes())
        self.assertEqual(report["samples_sha256"], digest(HERE / "samples.csv"))
        self.assertEqual(report["checks_sha256"], digest(HERE / "checks.json"))
        self.assertEqual(report["rounds"], ROUNDS)
        self.assertEqual(len(report["cpu"]), 1)
        choices = Catalog(EVIDENCE).cases
        with (HERE / "samples.csv").open() as file:
            rows = [dict(r, round=int(r["round"]), cold=int(r["cold"]), hot=int(r["hot"]))
                    for r in csv.DictReader(file)]
        self.assertEqual(Counter(r["choice"] for r in rows), {c.name: ROUNDS for c in choices})
        self.assertEqual(summarize(rows, choices, ROUNDS), report["nanoseconds"])
        rows[0]["first"] = "cold" if rows[0]["first"] == "hot" else "hot"
        with self.assertRaisesRegex(ValueError, "incorrect edit sequence"):
            summarize(rows, choices, ROUNDS)
