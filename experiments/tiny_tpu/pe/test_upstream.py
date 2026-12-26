"""Validate the Verilator trace reader without invoking an HDL compiler."""
import unittest

from .oracle import vectors
from .upstream import compare


class UpstreamTrace(unittest.TestCase):
    def setUp(self):
        self.rows = list(vectors("Pe", quick=True))[:4]
        # Event, actual input pins, act_out, psum_out, dbg_weight.
        self.lines = [
            "1 0 0 1 fe 03 0000000b 00 00000000 00",
            "2 1 0 1 fe 03 0000000b 00 00000000 00",
            "3 0 1 1 fe 03 0000000b 00 00000000 00",
            "4 1 1 1 fe 03 0000000b 03 0000000b fe",
            "DONE",
        ]

    def test_first_difference_cannot_hide_bad_tail(self):
        compare("Pe", self.rows, self.lines)
        self.lines[1] = self.lines[1][:-2] + "02"
        self.lines[3] = self.lines[3][:-2] + "ff"
        with self.assertRaisesRegex(ValueError, "Pe event 2 signal=dbg_weight expected=0 actual=2"):
            compare("Pe", self.rows, self.lines)
        self.lines[3] = self.lines[3][:-2] + "xx"
        with self.assertRaisesRegex(ValueError, "bad event 4"):
            compare("Pe", self.rows, self.lines)

    def test_incomplete_or_misdelivered_input(self):
        for bad in (self.lines[:-1], self.lines[1:], self.lines + ["DONE"],
                    [self.lines[1], self.lines[0], *self.lines[2:]]):
            with self.assertRaises(ValueError):
                compare("Pe", self.rows, bad)
        for replacement in ("1", "2", "00", "z"):
            changed = self.lines[0].replace("1 0", f"1 {replacement}", 1)
            with self.assertRaisesRegex(ValueError, "clk"):
                compare("Pe", self.rows, [changed, *self.lines[1:]])
