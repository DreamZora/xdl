import json
import unittest

from . import HERE
from .report import CASES, parse


class Evidence(unittest.TestCase):
    def test_results(self):
        data = json.loads((HERE/"results.json").read_bytes())
        reference = json.loads((HERE.parent/"stage82patch/check/results.json").read_bytes())
        self.assertEqual(data["identity"]["compiler"], reference["identity"]["compiler"])
        self.assertEqual(data["identity"]["libraries"], {c: lib for c, lib, *_ in CASES})
        self.assertEqual(set(data["phases"]), {"initial", "modified"})
        for name, phase in data["phases"].items():
            modified = name == "modified"
            modes = reference["phases"][name]["modes"].values()
            self.assertEqual([v["hardware"]["results"]["v"]["trace"] for v in modes], phase["trace"])
            self.assertEqual(len(set(phase["state"].values())), 89+modified)
            self.assertEqual(len(phase["scenarios"]), 6)
            for corner, *_ in CASES:
                base = phase["scenarios"][corner+"-base"]
                self.assertEqual(base["status"], "met")
                self.assertEqual(base["observed"], base["expected"])
                self.assertEqual(base["expected"], 2*phase["pairs"])
                groups = base["groups"]
                self.assertEqual(sum(groups[g]["pairs"] for g in ("Q_D", "Q_out", "in_D", "in_out")),
                                 phase["pairs"])
                self.assertEqual(groups["reset_D"]["pairs"], phase["registers"])
                self.assertEqual(groups["reset_out"]["pairs"], phase["outputs"])
                if modified:
                    self.assertEqual(groups["bypass"]["pairs"], 13)
            prefix = CASES[1][0]+"-"
            self.assertEqual(phase["scenarios"][prefix+"tight"]["status"], "violated")
            for scenario in ("cut", "missing"):
                row = phase["scenarios"][prefix+scenario]
                self.assertEqual(row["status"], "incomplete")
                self.assertEqual(row["missing"], [["rst", "wr_ready", k] for k in ("min", "max")])
                self.assertEqual(len(row["warnings"]), 2 if scenario == "missing" else 0)

    def test_silent_cut_not_accepted_as_base(self):
        graph = dict(pairs=[["rst", "wr_ready"]], regs=[], inputs=["rst"], outputs=["wr_ready"])
        text = ("CLOCK clk 10.000000\nPORT clk\nPORT rst\nPORT wr_ready\n"
                "CHECK rst wr_ready min\nMISSING\nCHECK rst wr_ready max\nMISSING\nEND 2\n")
        self.assertEqual(len(parse(text, graph, "cut")[1]), 2)
        with self.assertRaises(ValueError):
            parse(text, graph, "base")
        with self.assertRaises(ValueError):
            parse(text.replace("END 2", "END 1"), graph, "cut")
