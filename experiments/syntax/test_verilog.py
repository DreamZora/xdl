"""Structural checks complement the independent RTL dialect simulation probes."""

import unittest

from .frontend import compile_source
from .project import Project
from .systemverilog import emit
from .verilog_probes import KEYWORDS
from .verify_rtl import ROOT


class VerilogTests(unittest.TestCase):
    def test_wrap_then_widen(self):
        d = compile_source("""module Sum(in a: uint[8], in b: uint[8], out y: uint[9]) {
            drive y = (a +% b) +& a
        }""")
        sv = emit(d)
        v = emit(d, target="v")
        self.assertIn("9'(8'(a + b) + a)", sv)
        self.assertNotIn("'(", v)
        self.assertIn("wire [7:0] xdl$width$0 = (a + b);", v)
        self.assertIn("wire [8:0] xdl$width$1 = (xdl$width$0 + a);", v)
        self.assertEqual(emit(d, target="sv"), sv)

    def test_clocked_constructs(self):
        def example(path):
            return compile_source((ROOT / "examples" / path).read_text())

        ram = example("storage/ram.xdl")
        rtl = emit(ram, target="v")
        self.assertNotIn("for (integer", rtl)
        self.assertIn("integer xdl$cells$ram$i;", rtl)
        self.assertIn("for (integer", emit(ram))
        for mode in ("high", "low"):
            latch = example(f"clocks/{mode}.xdl")
            self.assertIn("always @* begin", emit(latch, target="v"))
            self.assertIn("always_latch begin", emit(latch))
        dual = example("clocks/both.xdl")
        with self.assertRaisesRegex(ValueError, "E_TARGET"):
            emit(dual, target="v")
        self.assertIn("posedge clk or negedge clk", emit(dual, target="v", simulation=True))

    def test_keywords_survive_hierarchy_and_target_changes(self):
        build = Project().build(KEYWORDS, "Wrapper")
        for target in ("sv", "v", "sv"):
            rtl = build.rtl(target=target)
            self.assertIn(r"module \always (", rtl)
            self.assertIn(r"\always  \case (", rtl)
            self.assertIn(r".\input (", rtl)
            self.assertIn(r".\output (case$output)", rtl)
            self.assertEqual("'(" in rtl, target == "sv")

    def test_long_arithmetic_chain(self):
        expression = " +% ".join(["a"] * 1200)
        d = compile_source(
            "module Chain(in a: uint[1], out y: uint[1]) { drive y = " + expression + " }"
        )
        self.assertEqual(emit(d, target="v").count(" + "), 1199)
