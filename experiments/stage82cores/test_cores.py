from copy import deepcopy
from unittest import TestCase

from ..stage82delivery import read
from . import HERE
from .report import collect, verify


class CoreScheduling(TestCase):
    def test_all_attempts(self):
        report = collect(HERE)
        self.assertEqual(report, read(HERE/"summary.json"))
        self.assertIsNone(report["selected"])
        self.assertEqual(report["results"], {})
        for w in report["scheduling"][2]:
            self.assertEqual(sum(r["children"] for table in w["totals"].values()
                                 for r in table.values()), 360)

    def test_missing_or_incorrect_isolation(self):
        good = read(HERE/"run3/1.json.gz")
        for fault in ("inheritance", "affinity", "monitor"):
            row = deepcopy(good)
            sample = row["runs"]["r6c"][0]["values"]["A"]["netmap"]
            if fault == "inheritance":
                sample["private_core"] = False
            elif fault == "affinity":
                sample["affinity"].append(100)
            else:
                row["monitor"] = [row["cpu"]]
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                verify(row)
