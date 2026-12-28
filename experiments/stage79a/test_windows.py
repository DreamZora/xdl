"""Recompute both windows and reject incomplete or ineligible comparisons."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
from unittest import TestCase

from . import PHASES, issues, statistics, summarize

HERE = Path(__file__).resolve().parent


class Windows(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = [json.loads(gzip.decompress((HERE/f"{i}.json.gz").read_bytes())) for i in (1, 2)]

    def test_reports(self):
        pins = json.loads((HERE.parent / "stage77/rc1/unified.json").read_bytes())
        self.assertEqual(self.data[0]["cases"], self.data[1]["cases"])
        for window in self.data:
            self.assertEqual(window["binaries"], [pins[k]["compiler"] for k in ("baseline", "package")])
            self.assertEqual(issues(window), ["core-occupancy"])
            for name, stats in summarize(window).items():
                case = window["cases"][name]
                self.assertEqual(set(case["controls"]), {"file", "stale", "space"})
                self.assertEqual(set(case["artifacts"]), set(PHASES[name]))
                self.assertTrue(all(s["direction"] == "uncertain" for s in stats.values()))
                self.assertGreater(stats["verify"]["p50_p95"]["B"][0],
                                   stats[PHASES[name][-1]]["p50_p95"]["B"][0])

    def test_incomplete(self):
        for mode in ("order", "phase", "core", "samples"):
            row = deepcopy(self.data[0])
            first = row["runs"]["r6c"][0]
            if mode == "order":
                first["order"] = "BRA"
            elif mode == "phase":
                del first["values"]["A"]["netmap"]
            elif mode == "core":
                first["values"]["B"]["sv"]["cpu"] = -1
            else:
                del row["samples"][5]["siblings"]
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                summarize(row)

    def test_triple(self):
        for times, direction in [((100, 80, 100), "faster"), ((100, 110, 100), "slower"),
                                 ((100, 104, 102), "uncertain"), ((100, 180, 130), "uncertain")]:
            self.assertEqual(statistics([times]*12)["direction"], direction)
        with self.assertRaises(ValueError):
            statistics([(100, 104, 102)]*11)
