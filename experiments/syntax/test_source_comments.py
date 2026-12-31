"""Source traceability must not affect hardware or invalidate unrelated names."""

import re
import unittest

from .frontend import compile_source
from .project import Project
from .test_instances import pair_sources
from .verify_rtl import ROOT


class SourceComments(unittest.TestCase):
    def test_statement_and_intermediate_sites(self):
        src = "examples/shift/next.xum"
        text = (ROOT / src).read_text()
        project = Project()
        for prefix, line in (("", 7), ("// a\n// b\n", 9), ("", 7)):
            files = {src: text.replace("        next", prefix + "        next")}
            build = project.build(files, "ShiftIn")
            for target in ("v", "sv"):
                annotated = build.rtl(target=target)
                self.assertIn("module ShiftIn(  // xumi:examples/shift/next.xum:1:8", annotated)
                self.assertIn("history;  // xumi:5:13", annotated)
                self.assertIn("always @(posedge clk) begin  // xumi:4:10", annotated)
                self.assertRegex(annotated, rf"history <= \(enable .*;  // xumi:{line}:31")
                if target == "v":
                    self.assertRegex(annotated, rf"history\$slice = .*;  // xumi:{line}:33")
                plain = build.rtl(target=target, comments=False)
                self.assertEqual(plain, compile_source(text).rtl(target=target, comments=False))
                self.assertEqual(annotated, Project().build(files, "ShiftIn").rtl(target=target))
                self.assertEqual(annotated, build.rtl(target=target))

    def test_block_origins_and_plain_output(self):
        for stem, sites in {
            "ram": [("cells [", 9), ("result;", 10), ("$wa =", 11)],
            "async_fifo": [("$w_gray;", 8), ("$push =", 11), ("$pop =", 15)],
        }.items():
            text = (ROOT / f"examples/storage/{stem}.xum").read_text()
            design = compile_source(text)
            for target in ("v", "sv"):
                rtl = design.rtl(target=target)
                for fragment, line in sites:
                    self.assertRegex(rtl, rf"{re.escape(fragment)}.*// xumi:{line}:")
                self.assertEqual(re.sub(r"  // xumi:.*", "", rtl),
                                 design.rtl(target=target, comments=False))

    def test_each_definition_and_instance_has_its_own_origin(self):
        build = Project().build(pair_sources(), "Pair")
        for target in ("v", "sv"):
            rtl = build.rtl(target=target)
            self.assertEqual(rtl.count("xumi:examples/counter/next.xum:1:8"), 2)
            self.assertIn("module Lane$W$8(  // xumi:examples/hierarchy/Lane.xum:1:8", rtl)
            self.assertRegex(rtl, r"Lane\$W\$8 narrow\(.*// xumi:7:14")
            self.assertRegex(rtl, r"Lane\$W\$16 wide\(.*// xumi:8:14")
            self.assertEqual(re.sub(r"  // xumi:.*", "", rtl), build.rtl(target=target, comments=False))

    def test_path_cannot_start_a_directive_or_add_rtl(self):
        design = compile_source("module Top(in a: bit, out b: bit) { drive b = a }")
        for target in ("v", "sv"):
            filename = "verilator folder/line\nendmodule\r.xum"
            rtl = design.rtl(target=target, source=filename)
            self.assertIn(r"// xumi:verilator folder/line\nendmodule\r.xum:1:8", rtl)
            self.assertEqual(rtl.splitlines()[1].strip(), "input wire a,  // xumi:1:15")
