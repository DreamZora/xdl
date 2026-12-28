from copy import deepcopy
from unittest import TestCase

from . import HERE
from .report import collect, read, window


class FixedCores(TestCase):
    def test_shared(self):
        folder = HERE/"shared"
        report = collect(folder)
        self.assertEqual(report, read(folder/"summary.json"))
        self.assertFalse(report["quiet"])
        self.assertTrue(report["windows"][1]["results"]["n4b"]["wall"]["tail"])
        for name, case in report["results"].items():
            self.assertFalse(report["memory"][name]["review"])
            for value in case.values():
                self.assertTrue(value["equivalent"])
                self.assertFalse(value["tail_risk"])
                self.assertEqual(value["direction"], "uncertain")

    def test_missing_evidence(self):
        source = read(HERE/"shared/1.json.gz")
        for fault in ("monitor", "group", "core", "time", "load", "topology", "order", "partition"):
            row = deepcopy(source)
            child = row["runs"]["n4b"][0]["values"]["B"]["v"]
            if fault == "monitor":
                row["monitor"] = [26]
            elif fault == "group":
                child["private_core"] = False
            elif fault == "core":
                child["affinity"] = [12]
            elif fault == "time":
                child["cpu_ns"] = 0
            elif fault == "load":
                row["samples"] = row["samples"][:6]
            elif fault == "topology":
                row["preflight"]["groups"].remove([10, 26])
            elif fault == "order":
                row["runs"]["r6c"].pop()
            else:
                row["mode"] = "partition"
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                window(row, 0, row["mode"])
