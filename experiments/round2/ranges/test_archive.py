import json
from pathlib import Path
import unittest

from .cases import EXPECTED, ROOT, SOURCES
from .timing import summarize
from .trials import PROJECTS


class Archive(unittest.TestCase):
    def test_measurements(self):
        report = json.loads(Path(__file__).with_name("cost.json").read_text())
        pairs = report["pairs"]
        self.assertEqual(len(pairs), 101)
        self.assertEqual(report["summary"], summarize(pairs))
        for index, row in enumerate(pairs):
            self.assertEqual(row["first"], ("decode", "check")[index % 2])
            self.assertTrue(row["check"] > 0 and row["decode"] > 0)

    def test_observations(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertFalse(report["quick"])
        self.assertEqual(report["sources"], SOURCES)
        self.assertEqual(report["nearest_points"], 1 << 17)
        self.assertEqual(report["replays"]["interpreter"],
                         dict(Quant=14717, FixedPipe=1767, Counter=20, Writeback=212))
        self.assertEqual(report["replays"]["orc"],
                         dict(Quant=14717, FixedPipe=1767, Counter=20, Writeback="E_TARGET"))
        self.assertEqual(report["artifacts"].keys(), PROJECTS.keys())
        for targets in report["artifacts"].values():
            self.assertEqual(set(targets), {"sv", "v", "rtlil", "gates"})
            for digest in targets.values():
                self.assertEqual(len(bytes.fromhex(digest)), 32)

    def test_locations_and_decisions(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        checks = report["diagnoses"]
        self.assertEqual(checks.keys(), EXPECTED.keys())
        for name, (status, line) in EXPECTED.items():
            row = checks[name]
            self.assertEqual(row["status"], status)
            site = row["site"]
            self.assertEqual(site["line"], line)
            text = (ROOT / site["file"]).read_text().splitlines()[line-1]
            token = text[site["column"]-1:site["end_column"]-1]
            self.assertEqual(token, "+%" if line == 11 else "?")
        self.assertEqual(checks["interface_34"]["bound"], [-6442451328, 6442451325])
        self.assertEqual(checks["layer_22"]["bound"], [-1317120, 1327488])
        self.assertEqual(checks["register_17"]["witness"]["encoded"], -512)
        self.assertEqual(checks["reachable_17"]["bound"], [-383, 384])
        self.assertEqual(checks["address_job"]["bound"], [0, 174])
        self.assertEqual(checks["counter"]["witness"]["encoded"], 0)
        self.assertEqual(report["signs"]["observations"][1],
                         dict(x=-128, expected=-2, half_up=-1, zero_extend=127))
