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
        self.assertIn("wire [7:0] y$add = (a + b);", v)
        self.assertIn("wire [8:0] y$add_wide = (y$add + a);", v)
        self.assertEqual(emit(d, target="sv"), sv)

    def test_temporary_names_are_local_to_the_destination(self):
        source = """module Sum(in a: uint[8], out y: uint[8]) {
            drive y = a +% a +% a
        }"""
        edited = source.replace("drive y", "let unused = a +% 1\n    drive y")
        for text in (source, edited):
            v = emit(compile_source(text), target="v")
            self.assertIn("wire [7:0] y$add = (a + a);", v)
            self.assertIn("wire [7:0] y$add$2 = (y$add + a);", v)
            self.assertIn("assign y = y$add$2;", v)

    def test_instance_argument_and_output_names_do_not_collide(self):
        sources = {
            "leaf": "module Leaf(in arg: uint[8], out add: uint[8]) { drive add = arg }",
            "top": """module Top(in a: uint[8], out y: uint[8]) {
                inst xdl = Leaf(arg = a +% 1)
                drive y = xdl.add
            }""",
        }
        rtl = Project().build(sources, "Top").rtl(target="v")
        self.assertIn("wire [7:0] xdl$add;", rtl)
        self.assertIn("wire [7:0] xdl$arg$add = ", rtl)
        self.assertIn(".arg(xdl$arg$add), .add(xdl$add)", rtl)

    def test_memory_and_channel_operands_have_roles(self):
        ram = (ROOT / "examples/storage/ram.xdl").read_text()
        ram = ram.replace("write cells(waddr, wdata", "write cells(waddr +% 1, wdata -% 1")
        v = emit(compile_source(ram), target="v")
        self.assertIn("cells$waddr$add =", v)
        self.assertIn("cells$wdata$sub =", v)
        fifo = (ROOT / "examples/storage/async_fifo.xdl").read_text()
        fifo = fifo.replace("send link(valid_in, data_in)", "send link(valid_in, data_in +% 1)")
        self.assertIn("link$payload$add =", emit(compile_source(fifo), target="v"))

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
