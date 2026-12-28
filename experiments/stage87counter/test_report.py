"""The two windows must retain workload, order, phase, and recovery checks."""
from collections import Counter
import copy
import unittest

from ..stage83legacy import read
from . import HERE
from .report import audit, compare, schedule


class CounterReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read(HERE / "samples.json.gz")

    def test_predeclared_run(self):
        report = audit(self.data)
        self.assertEqual(report["10"]["buffer"]["wall"]["delta_pct"], 1.754)
        self.assertEqual(report["12"]["probe"]["wall"]["delta_pct"], -1.312)
        modes = [m for c, _, m, _ in schedule() if c == 10]
        self.assertEqual(Counter(modes), {"probe": 36, "stream": 36, "buffer": 36})

    def test_use_same_round_not_ratio_of_medians(self):
        result = compare(dict(base=[10, 20, 100], test=[20, 4, 200], repeat=[9, 22, 101]))
        self.assertEqual(result["delta_pct"], 100)
        self.assertEqual(result["noise_pct"], 10)

    def test_missing_or_invalid(self):
        for change in ("order", "trace", "fault", "phases", "rows", "wall"):
            with self.subTest(change=change), self.assertRaises(ValueError):
                data = copy.deepcopy(self.data)
                probe = next(r["metrics"] for r in data["samples"] if r["mode"] == "probe")
                if change == "order":
                    data["samples"].pop()
                elif change == "trace":
                    data["input"]["events"] = True
                elif change == "fault":
                    data["controls"]["stream.test"]["index"] += 1
                elif change == "phases":
                    del probe["phases"]["compare"]
                else:
                    probe[change] -= 1
                audit(data)
