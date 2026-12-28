from copy import deepcopy
import unittest

from ..stage82delivery import read
from . import HERE
from .recheck import boundary, compare


class Recheck(unittest.TestCase):
    def test_independent_series(self):
        first, second = HERE / "results", HERE / "repeat"
        assessment = compare(first, second)
        self.assertEqual(len(assessment["initial"]["risks"]), 6)
        self.assertEqual(assessment["repeat"]["risks"], [
            ["n4b", "reordered", "wall"], ["r6c", "duplicate", "wall"]])
        self.assertEqual(len(assessment["repeat"]["stop"]), 7)
        with self.assertRaisesRegex(ValueError, "reused measurement"):
            compare(first, first)

    def test_stale_table_coverage(self):
        record = read(HERE / "repeat/limits.json.gz")
        self.assertEqual(set(boundary(record)), {"single", "r6c"})
        for name, count in (("single", 209010), ("r6c", 109539)):
            rows = record["cases"][name]["coverage"].values()
            self.assertEqual([sum(t) for t in zip(*(v for r in rows for v in r.values()))],
                             [count, count])
        for fault in ("zero", "unchanged", "missing", "precedence", "program", "source", "partial"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                data = deepcopy(record)
                item = data["cases"]["single"]
                if fault == "zero":
                    for counters in item["coverage"]["Ram"].values():
                        counters[1] = 0
                elif fault == "unchanged":
                    item["files"]["tables"] = item["files"]["active"]
                elif fault == "missing":
                    del item["results"]["truncated"]
                elif fault == "precedence":
                    item["results"]["tables"] = item["results"]["older"]
                elif fault == "program":
                    data["programs"]["B"] = data["programs"]["A"]
                elif fault == "source":
                    item["inputs"].clear()
                elif fault == "partial":
                    item["samples"].pop()
                boundary(data)
