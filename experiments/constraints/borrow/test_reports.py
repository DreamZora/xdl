"""Reparse the actual logs and exercise failure detection without any EDA tools."""

import gzip
from hashlib import sha256
import json
import unittest

from ...holdout import recorded
from ...sta_probe.ihp.check import CASES
from .analyze import SCENES, analyze, crosscheck
from .build import CELLS, FORMATS, HERE, ROOT


class Reports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())
        cls.corpus = gzip.decompress((HERE/"reports.json.gz").read_bytes())
        cls.logs = json.loads(cls.corpus)

    def test_archive(self):
        self.assertEqual(sha256(self.corpus).hexdigest(), self.report["logs_sha256"])
        libraries = {name: expected for name, expected, *_ in CASES}
        self.assertEqual(self.report["libraries"], libraries)
        self.assertEqual({f: sha256(recorded(HERE/f)).hexdigest() for f in ("check.tcl", "latch_map.v")}, self.report["scripts"])
        required = set()
        for level in CELLS:
            design = self.report["designs"][level]
            self.assertEqual(design["sha256"], sha256(recorded(ROOT/"examples/clocks"/(level+".xdl"))).hexdigest())
            self.assertEqual((design["events"], design["driver"]["line"]), (9, 3))
            self.assertEqual(set(design["exports"]), set(FORMATS))
            self.assertEqual(len({r["netlist_sha256"] for r in design["exports"].values()}), 1)
            for corner in libraries:
                cases = {}
                for scene in SCENES:
                    name = f"{level}/{corner}/{scene}"
                    required.add(name)
                    cases[scene] = analyze(self.logs[name], level, scene)
                crosscheck(cases, level)
                self.assertEqual(cases, design["scenes"][corner])
        self.assertEqual(set(self.logs), required)
        self.assertEqual(set(self.report["sta_ns"]), {f"{f}/{n}" for f in FORMATS for n in required})
        self.assertTrue(all(ns > 0 for ns in self.report["sta_ns"].values()))

    def test_stale_partial_and_misleading_reports(self):
        base = self.logs["high/typ_1p20V_25C/base"]
        for old, new, reason in [
            ("BEGIN high", "BEGIN low", "stale"),
            ("END high base", "", "incomplete"),
            ("clock portgate (rise edge)", "clock portgate (fall edge)", "wrong edges"),
            ("portgate pulse width                    4.000000", "portgate pulse width    5.000000", "window"),
            ("actual time borrow                      2.000234", "actual time borrow    1.000234", "borrowed"),
            ("2.000234    2.000234   time given", "1.000234    2.000234   time given", "arrival"),
            ("positive level-sensitive latch", "positive edge-triggered flip-flop", "polarity"),
        ]:
            self.assertIn(old, base)
            with self.subTest(old=old), self.assertRaisesRegex(ValueError, reason):
                analyze(base.replace(old, new, 1), "high", "base")
        cut = self.logs["high/typ_1p20V_25C/cut"].replace("high cut", "high base")
        with self.assertRaisesRegex(ValueError, "missing checks"):
            analyze(cut, "high", "base")
        unsupported = self.logs["high/typ_1p20V_25C/per_edge"]
        with self.assertRaisesRegex(ValueError, "tool error"):
            analyze(unsupported.replace("high per_edge", "high base"), "high", "base")


if __name__ == "__main__":
    unittest.main()
