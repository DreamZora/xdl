"""Small Icarus-format traces exercise the VCD checker without any external tools."""
from io import StringIO
import unittest

from .wave import samples


PINS = {
    "Capture.clk": (("tb", "dut", "clk"), 1),
    "Capture.data": (("tb", "dut", "data"), 8),
    "Capture.buf.saved": (("tb", "dut", "buf", "saved"), 8),
}
VCD = """$scope module tb $end
$scope module dut $end
$var wire 1 ! clk $end
$var wire 8 # data [7:0] $end
$scope module buf $end
$var reg 8 # saved [7:0] $end
$upscope $end
$upscope $end
$upscope $end
$enddefinitions $end
#0
$dumpvars
bx #
0!
$end
#2
1!
b0 #
#4
0!
#5
b11 #
#7
b111 #
1!
#9
0!
#10
"""


class Wave(unittest.TestCase):
    def test_alias_and_settled_phases(self):
        self.assertEqual(list(samples(StringIO(VCD), PINS, 2)), [
            {"Capture.clk": clk, "Capture.data": value, "Capture.buf.saved": value}
            for clk, value in ((1, 0), (0, 3), (1, 7))])

    def test_bad_trace(self):
        for old, new, error in (
            ("module buf", "module other", "Capture.buf.saved"),
            ("wire 8", "wire 7", "Capture.data"),
            ("b11 #", "b1x #", "unknown"),
            ("#7", "#8", "timestamp"),
            ("#7\n", "#7\n1!\n", "clock"),
            ("#10", "", "incomplete"),
        ):
            with self.subTest(old=old, new=new), self.assertRaisesRegex(ValueError, error):
                list(samples(StringIO(VCD.replace(old, new)), PINS, 2))
