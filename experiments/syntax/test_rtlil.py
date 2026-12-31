"""Structural guards on the direct RTLIL path. No Yosys needed here."""

import unittest

from .frontend import compile_source
from .rtlil import emit
from .verify_rtl import ROOT


def example(path, **params):
    return emit(compile_source((ROOT / "examples" / f"{path}.xum").read_text(), params))


class RTLILTests(unittest.TestCase):
    def test_unsigned_widths_and_nested_slices(self):
        d = compile_source("""module M(in always: uint[65], out end: uint[3]) {
            let wide = always +& 18446744073709551616
            drive end = slice(slice(cat(wide, always), 130, 64), 5, 3)
        }""")
        text = emit(d, symbol="M$W$65")
        self.assertEqual(text, emit(d, symbol="M$W$65"))
        self.assertIn(r"module \M$W$65", text)
        self.assertIn(r"parameter \Y_WIDTH 66", text)
        self.assertIn(r"connect \B 65'1" + "0" * 64, text)
        self.assertIn(r"connect \A \always", text)
        self.assertIn(r"connect \end $xumi$", text)
        self.assertIn("[130:64]", text)
        self.assertIn("[5:3]", text)
        self.assertNotIn("[130:64] [5:3]", text)

    def test_trigger_and_reset_contracts(self):
        with self.assertRaisesRegex(ValueError, "E_TARGET.*dual-edge"):
            example("clocks/both")
        text = example("clocks/falling")
        self.assertIn("cell $sdff ", text)
        self.assertIn(r"parameter \CLK_POLARITY 1'0", text)
        self.assertIn(r"parameter \SRST_POLARITY 1'0", text)
        for name, polarity in (("high", 1), ("low", 0)):
            text = example("clocks/" + name)
            self.assertIn("cell $dlatch ", text)
            self.assertIn(r"parameter \EN_POLARITY 1'" + str(polarity), text)
        text = example("clocks/level")
        self.assertEqual(text.count("cell $adff "), 3)
        self.assertEqual(text.count(r"attribute \ASYNC_REG"), 3)
        self.assertIn(r"parameter \ARST_VALUE 2'11", text)
        self.assertIn(r"parameter \ARST_POLARITY 1'0", text)

    def test_memory_shapes_and_channel_state(self):
        text = example("storage/fifo", D=3, W=17)
        self.assertEqual(text.count("cell $mem_v2 "), 1)
        self.assertIn(r"parameter \SIZE 3", text)
        self.assertIn(r"parameter \ABITS 2", text)
        self.assertIn(r"parameter \INIT 51'x", text)
        self.assertIn(r"parameter \RD_CLK_ENABLE 1'0", text)
        self.assertIn(r"parameter \WR_CLK_ENABLE 1'1", text)
        self.assertEqual(example("storage/event").count("cell $adff "), 12)
        text = example("storage/async_fifo", W=1, D=2)
        self.assertEqual(text.count(r"attribute \ASYNC_REG"), 10)
        self.assertIn(r"parameter \ABITS 1", text)
        self.assertIn(r"connect \WR_CLK \clk_src", text)

    def test_long_chain_is_iterative(self):
        expression = " ^ ".join(["a"] * 1200)
        text = emit(compile_source("module M(in a: bit, out b: bit) { drive b = " + expression + " }"))
        self.assertEqual(text.count("cell $xor "), 1199)
