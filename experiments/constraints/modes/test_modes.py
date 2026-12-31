"""Offline checks against a distinct single-corner run and archived full paths."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...holdout import original
from ...stage7d.measure import digest
from ...stage10 import CHECKS, FORMATS, ROOT
from ...sta_probe.ihp.check import CASES
from . import CONTROL, CORNERS, FAST, HERE, LIMITS, SLOW, VIEWS, envelope, inventory
from .analysis import clean, load, save, summarize
from .faults import omissions
from .measure import fs, observation

ARCHIVE = HERE / "evidence"


class Results(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((ARCHIVE / "report.json").read_text())
        cls.tables = {fmt: load(ARCHIVE / fmt) for fmt in FORMATS}

    def test_inventory(self):
        self.assertEqual(self.report["liberty"], {c: h for c, h, *_ in CASES})
        for mode in LIMITS:
            item = self.report["modes"][mode]
            self.assertEqual(item["sdc"], digest(ARCHIVE / f"{mode}.sdc"))
            for src in item["timing_files"]:
                path = HERE if src["file"] == "peripheral.xdlt" else ROOT / "examples/stage10"
                self.assertEqual(src["sha256"], digest(original(path) / src["file"]))
        for fmt in FORMATS:
            path = ARCHIVE / fmt
            data = json.loads((path / "mapping.json").read_text())
            self.assertEqual((data["sums"], data["netlist"]), (256, digest(path / "mapped.v")))
            self.assertEqual(len(self.report[fmt]["runs"]), 17)
            self.assertEqual(len(self.report[fmt]["joint"]), 4)
            for joint in self.report[fmt]["joint"].values():
                self.assertEqual(joint, dict(matched=246, without_corner={FAST: 41, SLOW: 41}))

    def test_separate_reference(self):
        for fmt, tables in self.tables.items():
            count = 0
            p = ROOT / "experiments/stage10/evidence" / fmt / "slack_ns.tsv"
            with p.open() as f:
                for row in csv.DictReader(f, delimiter="\t"):
                    for corner in CORNERS:
                        for mode, tag in ((CONTROL, "base"), ("speed", "tight")):
                            key = (mode, corner, row["launch"], row["capture"], row["mode"])
                            self.assertEqual(tables[key].slack, fs(row[corner+"-"+tag]))
                            count += 1
            self.assertEqual(count, 492)
        self.assertEqual(self.tables["v"], self.tables["rtlil"])

    def test_envelopes(self):
        for fmt, tables in self.tables.items():
            grid = clean(tables)
            self.assertEqual(len(grid), 492)
            joined = envelope(grid)
            self.assertEqual(set(joined), set(CHECKS))
            summary = summarize(grid)
            summary["tied"] = sum(len(ties)>1 for _, ties in joined.values())
            self.assertEqual(summary["tied"], 36)
            self.assertEqual(json.loads(json.dumps(summary)), self.report[fmt]["totals"])
            with TemporaryDirectory() as tmp:
                save(Path(tmp), tables)
                for file in ("views.tsv", "worst.tsv"):
                    self.assertEqual(digest(Path(tmp) / file), digest(ARCHIVE / fmt / file))

    def test_faults(self):
        for fmt, tables in self.tables.items():
            grid = clean(tables)
            faults = self.report[fmt]["faults"]
            # The first duplicate depends on acquisition order, not TSV sorting.
            ordered = {(*view, *key): grid[(*view, *key)] for view in VIEWS for key in CHECKS}
            for key, audit in omissions(ordered).items():
                self.assertEqual(faults[key], audit)
            self.assertEqual(faults["missing_hold"]["result"]["observed"], 81)
            self.assertEqual(len(faults["wrong_budget"]["hidden"]), 5)
            for mode, swapped, count in (("speed", FAST, 16), ("peripheral", SLOW, 5)):
                wrong = faults[mode+"_swapped"]
                self.assertEqual(wrong["violations"][swapped], count)
                self.assertEqual(wrong["same_worst_slacks"], 82)
            with self.assertRaisesRegex(ValueError, "wrong mode"):
                inventory([(("bad", FAST, *CHECKS[0]), None)])
            with self.assertRaisesRegex(ValueError, "wrong reported corner"):
                broken = tables.copy()
                broken[("speed", FAST, *CHECKS[0])] = tables[("speed", SLOW, *CHECKS[0])]
                clean(broken)

    def test_path_details(self):
        for fmt in FORMATS:
            for mode, corner, slack in (("speed", SLOW, -466097), ("peripheral", FAST, -22299)):
                text = (ARCHIVE / fmt / f"{mode}.txt").read_text()
                query, report = text.split("\n", 1)
                _, start, end, kind = query.split()
                args = (start, end, kind, corner, mode, True)
                self.assertEqual(observation(report, *args).slack, slack)
                for bad in (report.replace("rise edge", "fall edge", 1),
                            report.replace("VIOLATED", "MET"), report.replace(corner, CORNERS[1]),
                            report.replace("OBSERVED", "LOST")):
                    with self.assertRaises(ValueError):
                        observation(bad, *args)
