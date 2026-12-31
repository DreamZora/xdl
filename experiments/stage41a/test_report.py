from decimal import Decimal
from tempfile import TemporaryDirectory
from itertools import product
from pathlib import Path
import unittest

from xumi_tools.project import digest
from ..stage41replay import verify
from ..stage30c import FORMATS
from ..stage30c.measure import load
from . import HERE, LIBRARIES
from .__main__ import DESIGNS
from .report import MODES, compare


class Coverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = load(HERE/"results.json")
        cls.runs = cls.archive["runs"]

    def test_inputs_and_mapped_replay(self):
        self.assertEqual(self.archive["libraries"], LIBRARIES)
        self.assertEqual(len(self.runs), 12)
        with TemporaryDirectory() as name:
            for group, (create, lags) in DESIGNS.items():
                for lag, fmt in product(lags, FORMATS):
                    key = f"{group}/{lag}-{fmt}"
                    work = Path(name)/key
                    work.mkdir(parents=True)
                    top, child, _ = create(work, lag)
                    row = self.runs[key]
                    self.assertEqual((row["top"], row["lag"], row["fmt"]), (top, lag, fmt))
                    for file in (top+".xum", child, "io.xumt"):
                        self.assertEqual(row["sha256"][file], digest(work/file))
                    trace = row["replay"]
                    if group == "fixed":
                        self.assertEqual(trace["observed"], 8753)
                        self.assertEqual(trace["sha256"]["events.jsonl"], digest(work/"events.jsonl"))
                        files = trace["sha256"]
                    else:
                        verify(trace, lag)
                        files = trace["files"]
                    self.assertEqual(row["sha256"]["mapped.v"], files["mapped.v"])

    def test_coverage_and_cut(self):
        self.assertEqual(sum(6*r["pairs"] for r in self.runs.values()), 226728)
        for key, row in self.runs.items():
            self.assertEqual(set(row["views"]), set(LIBRARIES))
            self.assertEqual(row["cut"]["missing"], 2)
            self.assertIn("missing or wrong ready_out -> ready_in min", row["cut"]["diagnostic"])
            for view in row["views"].values():
                groups = view["groups"]
                self.assertTrue({"rst", "tag", "backpressure", "ready_out"} <= groups.keys())
                if row["top"] == "Dispatch":
                    self.assertTrue({"queue", "cancel", "selector"} <= groups.keys())
                    self.assertEqual(groups["selector"]["max"]["checks"], {2: 1000, 3: 1067}[row["lag"]])
                for mode in MODES:
                    summary = view[mode]
                    self.assertEqual(groups["backpressure"][mode]["checks"], 1)
                    self.assertEqual(row["pairs"], summary["checks"])
                    for label in ("checks", "violations"):
                        self.assertEqual(sum(g[mode][label] for g in groups.values()), summary[label], key)
                    self.assertEqual(min(Decimal(g[mode]["ns"]) for g in groups.values()), Decimal(summary["ns"]))
                    self.assertEqual(summary["violations"] > 0, Decimal(summary["ns"]) < 0)

    def test_disappearing_paths_are_not_fixes(self):
        for name, changes in self.archive["changes"].items():
            old = self.runs["base/"+name]
            new = self.runs["active/"+name]
            self.assertEqual(new["flops"], old["flops"]+4)
            self.assertEqual(new["replay"]["trace"], old["replay"]["trace"])
            for corner, mode in product(LIBRARIES, MODES):
                delta = changes[corner][mode]
                self.assertEqual(old["pairs"], delta["common"]+delta["removed"])
                self.assertEqual(new["pairs"], delta["common"]+delta["added"])
                self.assertEqual(new["views"][corner][mode]["violations"],
                                 old["views"][corner][mode]["violations"] + delta["added_bad"]
                                 - delta["removed_bad"] + delta["broken"] - delta["fixed"])
        paths = compare({("a", "b", "max"): -8, ("a", "c", "max"): 2},
                        {("a", "c", "max"): -1, ("b", "c", "max"): -1}, "max")
        self.assertEqual([paths[k] for k in ("added_bad", "removed_bad", "broken", "fixed")], [1, 1, 1, 0])
