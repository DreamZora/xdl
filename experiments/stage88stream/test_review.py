import unittest

from ..stage82delivery import read
from . import HERE
from .review import assess


class Review(unittest.TestCase):
    def setUp(self):
        self.data = read(HERE / "results.json.gz")

    def test_record(self):
        result = assess(self.data)
        self.assertEqual(result["risks"], [])
        self.assertEqual(result["boundary"]["single"]["active"]["peak_kib"], [783816, 437536])
        self.assertEqual(result["boundary"]["r6c"]["tables"]["reduction_pct"], 42.63)
        self.assertEqual(result["monitor"]["samples"], 47)

    def test_invalid_records(self):
        for fault in ("patch", "binary", "source", "controls", "ram", "pair", "monitor",
                      "reordered", "file", "coverage", "diagnostic", "sample", "cost"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                data = read(HERE / "results.json.gz")
                single = data["cases"]["single"]
                if fault == "patch":
                    data["patch"] = ""
                elif fault == "binary":
                    data["programs"]["B"] = data["programs"]["A"]
                elif fault == "source":
                    data["sources"].clear()
                elif fault == "controls":
                    data["workload"]["cases"]["n4b"]["controls"].clear()
                elif fault == "ram":
                    del data["ram"]["plain"]["checks"]["gates/wires/duplicate"]
                elif fault == "pair":
                    data["mutations"].clear()
                elif fault == "monitor":
                    data["monitor_samples"] = data["monitor_samples"][:6]
                elif fault == "reordered":
                    del data["delivery"]["r6c"]["B"]["reordered"]
                elif fault == "file":
                    single["files"]["tables"] = single["files"]["active"]
                elif fault == "coverage":
                    single["coverage"].clear()
                elif fault == "diagnostic":
                    single["results"]["tables"] = single["results"]["older"]
                elif fault == "sample":
                    single["samples"].pop()
                else:
                    single["samples"][0]["peak_kib"] = 0
                assess(data)

    def test_limits_use_maxima_and_include_negative_paths(self):
        series = self.data["cases"]["single"]["samples"]
        data = self.data["delivery"]["n4b"]
        data["A"]["duplicate"] = 10000
        for inc in (0, 1):
            for row in series:
                if row["mode"] == "older":
                    row["peak_kib"] = 500000 if row["role"] == "A" else 350000
            series[3]["peak_kib"] = 400000 + inc
            data["B"]["duplicate"] = 11000 + inc
            expected = [["single", "older", "less than 20% reduction"],
                        ["n4b", "duplicate", "over 110%"]] if inc else []
            self.assertEqual(assess(self.data)["risks"], expected)
