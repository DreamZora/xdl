"""Delays are scalar in this measured subset. Do not accept missing or unequal arcs."""
import unittest

from .delay import maximum

SDF = """(TIMESCALE 1ps)
(INTERCONNECT a/O x/I0 (300:300:300) (300:300:300))
(INTERCONNECT x/O z/I2 (450:450:450) (450:450:450))
(INSTANCE a)
(IOPATH CLK O (540:540:540) (540:540:540))
(INSTANCE x)
(IOPATH I0 O (315:315:315) (315:315:315))
(INSTANCE z)
(IOPATH CLK O (540:540:540) (540:540:540))
(SETUPHOLD (posedge I2) (posedge CLK) (100:100:100) (0:0:0))
(SETUPHOLD (negedge I2) (posedge CLK) (100:100:100) (0:0:0))
"""
REG = dict(DFF_ENABLE="1")
CELLS = dict(a=dict(parameters=REG, connections={}),
             z=dict(parameters=REG, connections={"I2": [2]}))


class Path(unittest.TestCase):
    def test_cross_register_only(self):
        result = maximum(SDF, CELLS, "z/I2")
        self.assertEqual(result["delay_ps"], 1705)
        self.assertEqual(result["wire_ps"], 750)
        self.assertEqual(result["cell_ps"], 955)
        self.assertEqual(result["path"][0][0], "a/O")

    def test_missing_checks_wrong_unit_and_bad_attribution(self):
        for missing in ("1ps", "SETUPHOLD (negedge", "INTERCONNECT x", "IOPATH I0",
                        "540:540:540", "IOPATH CLK"):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                maximum(SDF.replace(missing, "missing", 1), CELLS)
        with self.assertRaisesRegex(ValueError, "critical endpoint"):
            maximum(SDF, CELLS, "a/I2")
