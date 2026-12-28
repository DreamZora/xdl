"""Recompute the length/depth contrast from the 55d executable and its fixtures."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage54perf.__main__ import ROUNDS, summarize
from .__main__ import LAYOUT, MODES, prepare, schedule

HERE = Path(__file__).resolve().parent


class Depth(unittest.TestCase):
    def test_pairs(self):
        with TemporaryDirectory() as tmp:
            _, inputs = prepare(Path(tmp))
        audit = json.loads((HERE.parent / "stage55install/audit.json").read_bytes())
        self.assertEqual(len(LAYOUT["wide"]), len(LAYOUT["deep"]))
        self.assertEqual([len(Path(v).parts) for v in LAYOUT.values()], [1, 1, 8])
        for trial in ("main", "recheck"):
            report = json.loads((HERE / (trial + ".json")).read_bytes())
            for key in ("compiler", "sv"):
                self.assertEqual(report[key], audit[key])
            self.assertEqual(report["inputs"], inputs)
            self.assertEqual(report["layout"], LAYOUT)
            self.assertEqual(report["summary"], summarize(report["rows"]))
            self.assertEqual([(row["round"], row["group"], row["order"]) for row in report["rows"]],
                             [(i, f"{mode}_{axis}", order) for i in range(ROUNDS)
                              for mode, axis, order in schedule(i)])
            counts = report["counts"]
            self.assertEqual(counts["wide"], counts["short"])
            self.assertEqual(counts["wide"], audit["counts"]["short"])
            for mode in MODES:
                deep = counts["deep"][mode].copy()
                links = deep.pop("readlink", 0)
                wide = counts["wide"][mode].copy()
                self.assertEqual(links - wide.pop("readlink", 0), 84 if mode == "native" else 0)
                self.assertEqual(deep, wide)
