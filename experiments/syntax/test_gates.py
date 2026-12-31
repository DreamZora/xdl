"""Check direct gate structure and arithmetic without invoking external tools."""

import unittest

from .frontend import compile_source
from .gates import Netlist, constant, emit
from .ir import Token
from .project import Project
from .verify_rtl import ROOT


def example(path, **params):
    return emit(compile_source((ROOT / "examples" / f"{path}.xum").read_text(), params))


class GateTests(unittest.TestCase):
    def test_carry_subtract_and_ordering(self):
        # Constant logic folds through the same bit traversal as variable nets.
        net = Netlist(Token("test", 1, 1))
        for bits in (1, 3, 4, 65):
            maximum = (1 << bits) - 1
            values = range(maximum + 1) if bits < 65 else (0, 1, 1 << 64, maximum)
            for x in values:
                a = constant(x, bits)
                for y in values:
                    b = constant(y, bits)
                    self.assertEqual(net.add(a, b), constant((x + y) & maximum, bits))
                    self.assertEqual(net.add(a, b, extend=True), constant(x + y, bits + 1))
                    self.assertEqual(net.add(a, b, subtract=True), constant((x - y) & maximum, bits))
                    self.assertEqual(net.less(a, b), constant(x < y, 1)[0])
                    self.assertEqual(net.equal(a, b), constant(x == y, 1)[0])
        self.assertEqual(net.cells, 0)

    def test_bit_cells_and_slicing(self):
        design = compile_source("""module M(in always: uint[65], in other: uint[65],
                                   out end: uint[66]) {
            let wide = other +& always
            drive end = cat(bit_at(wide, 65), slice(wide, 64, 0))
        }""")
        text = emit(design, symbol="M$W$65")
        self.assertEqual(text, emit(design, symbol="M$W$65"))
        self.assertIn(r"module \M$W$65", text)
        self.assertIn(r"connect \end { \wide [65] \wide [64]", text)
        self.assertIn(r"attribute \xumi_at ", text)
        self.assertIn("cell $_MUX_", text)
        self.assertIn("cell $_XOR_", text)
        self.assertNotIn("cell $add", text)

    def test_reset_and_clock_polarities(self):
        with self.assertRaisesRegex(ValueError, "E_TARGET.*dual-edge"):
            example("clocks/both")
        self.assertIn("cell $_SDFF_NN0_", example("clocks/falling"))
        self.assertIn("cell $_DLATCH_N_", example("clocks/low"))
        self.assertIn("cell $_DLATCH_P_", example("clocks/high"))
        phases = example("clocks/phases")
        self.assertEqual(phases.count("cell $_DFF_P_"), 1)
        self.assertEqual(phases.count("cell $_DFF_N_"), 1)
        level = example("clocks/level")
        self.assertEqual(level.count("cell $_DFF_NN1_"), 2)
        self.assertEqual(level.count("cell $_DFF_NP0_"), 2)
        self.assertEqual(level.count(r"attribute \ASYNC_REG"), 3)

    def test_cells_not_memory_macros(self):
        for depth in (1, 3, 8, 9):
            text = example("storage/fifo", W=17, D=depth)
            self.assertEqual(text.count("cell $_DFFE_PP_"), 17 * depth)
            self.assertNotIn("$mem", text)
        for mode in ("event", "async_fifo"):
            text = example("storage/" + mode)
            self.assertEqual(text.count("cell $_DFFE_PP_"), 0 if mode == "event" else 32)
            self.assertEqual(text.count(r"attribute \ASYNC_REG"), 10)
            for line in text.splitlines():
                if line.startswith("  cell "):
                    self.assertTrue(line.startswith("  cell $_"), line)

    def test_shared_definition_separate_instances(self):
        top = """module Pair(in clk: clock, in rst: bit, out a: uint[4], out b: uint[4]) {
            sync rising(clk) reset high(rst) {
                inst left = Counter[W = 4](clk = clk, rst = rst, clear = 0, enable = 1)
                inst right = Counter[W = 4](clk = clk, rst = rst, clear = 0, enable = 0)
                drive a = left.value
                drive b = right.value
            }
        }"""
        files = {"a": top, "b": (ROOT / "examples/counter/next.xum").read_text()}
        build = Project().build(files, "Pair")
        text = build.rtl(target="gates")
        self.assertEqual(text.count(r"module \Counter$W$4"), 1)
        self.assertEqual(text.count(r"cell \Counter$W$4"), 2)
        self.assertIn(r"connect \a { \left$value [3]", text)
        self.assertIn(r"connect \b { \right$value [3]", text)

    def test_long_expression_and_combinational_sharing(self):
        chain = " ^ ".join(["a"] * 1200)
        design = compile_source(f"""module Chain(in a: bit, out x: bit, out y: bit) {{
            drive x = {chain}
            drive y = {chain}
        }}""")
        self.assertEqual(emit(design).count("cell $_XOR_"), 1199)
