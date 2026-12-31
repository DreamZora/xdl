"""Audit the archived local extension and its equal-width wiring fault."""
import json
import unittest

from .__main__ import ANSWERS, HERE, inputs, package_files
from ..example_history import ROOT


class LocalResults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((HERE / "results.json").read_text())

    def test_physical_and_logical_coverage(self):
        self.assertEqual(self.record["package_sha256"], package_files(ROOT / "examples/stage54local/loom"))
        self.assertEqual(self.record["Lanes"], self.record["Alternate"])
        lane = self.record["Lanes"]
        self.assertEqual(lane["simulation"], dict(checked=512, engine="interpreter",
                                                   samples=512, status="ok"))
        self.assertEqual(lane["plain_verilog"], 512)
        self.assertEqual(lane["selected"], lane["auto"])
        good = lane["auto"]
        self.assertEqual(good["verification"], dict(cases=512, status="passed"))
        self.assertEqual(good["leaf"], dict(cell="LaneSwitch", gates={"$_MUX_": 8}, pin_bits=17))
        self.assertEqual((good["rtl_cases"], good["netlist_cases"], good["mismatches"]), (512, 512, 0))

    def test_crossed_pairs(self):
        bad = self.record["crossed"]
        # Swapping the two input words flips the position of both bits in each pair.
        crossed = [((value & 0x55) << 1) | ((value & 0xaa) >> 1) for value in ANSWERS]
        errors = [i for i, value in enumerate(crossed) if value != ANSWERS[i]]
        self.assertEqual(len(errors), 2 * (256 - 16))
        self.assertEqual(bad["mismatches"], len(errors))
        first = errors[0]
        self.assertEqual(bad["first"], dict(inputs(first), expected=ANSWERS[first], actual=crossed[first]))
        self.assertEqual(bad["rejection"]["exit"], 2)
        self.assertEqual(bad["verification"], dict(cases=0, status="not_run"))
