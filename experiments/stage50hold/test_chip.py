"""Rebuild the packed receipt checks and audit all four physical source paths offline."""
from hashlib import sha256
import json
import unittest

from ..syntax.check import packed
from . import HERE, SEAL, case, sealed
from .gates import expand
from .oracle import WIDTHS


class Chip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = json.loads((HERE / "results.json").read_bytes())
        cls.new = expand(cls.old, json.loads((HERE / "gates.json").read_bytes()))
        cls.results = json.loads((HERE / "chip.json").read_bytes())

    def test_artifacts(self):
        sealed()
        self.assertEqual(self.results["seal"], SEAL)
        self.assertEqual(self.results["hashes"]["old"], self.old["builds"]["interpreter"])
        self.assertEqual(self.results["hashes"]["compiler"], self.new["builds"]["interpreter"])
        self.assertEqual(self.results["hashes"]["model"],
                         "b5b2bcd86c0d6eea269015aaebff1d5fb66e7ec3f7eded0bde07406e5ac99527")
        plans = {"library": (self.old, "ordinary", "gates"), "previous": (self.old, "native", "gates"),
                 "current": (self.new, "native", "gates"), "word": (self.new, "native", "rtlil")}
        self.assertEqual(len(self.results["cases"]), len(WIDTHS)*len(plans))
        for widths in WIDTHS:
            design = case(*widths)
            inputs = {k: w for k, w in design.inputs.items() if k != "clk"}
            packed_rows = "".join(packed(inputs, pins) + packed(design.outputs, after) +
                                  packed(design.outputs, before) + "\n"
                                  for pins, after, before in design.vectors)
            for plan, (report, mode, target) in plans.items():
                record = self.results["cases"][f"{design.key}/{plan}"]
                expected = report["cases"][f"{design.key}/{mode}/clean"]
                self.assertEqual(record["netlist"], expected["outputs"][target]["sha256"])
                self.assertEqual(record["vectors"], expected["vectors"])
                self.assertEqual(record["stimulus"], sha256(packed_rows.encode()).hexdigest())
                self.assertEqual(record["cycles"], len(design.vectors))
                self.assertEqual(record["observations"], 2*len(design.vectors)-1)

    def test_physical_cells(self):
        lut = {"library": (52, 59, 271, 426, 789), "previous": (48, 59, 234, 389, 702),
               "current": (48, 59, 237, 383, 736), "word": (44, 51, 214, 370, 710)}
        for i, (a, b) in enumerate(WIDTHS):
            for plan, counts in lut.items():
                ff = 3*(a+b)+5-int(a == 1 and plan != "library")
                carry = (8, 9, 25, 36, 52)[i] if plan == "word" else 0
                record = self.results["cases"][f"Ledger_A{a}_B{b}/{plan}"]
                self.assertEqual(record["cells"], dict(SB_LUT4=counts[i], SB_DFFESR=ff, SB_CARRY=carry))
                self.assertEqual(record["flops"], ff)
