"""Check that each RTL branch uses the requested dialect and checks the full suite."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import check_formats, equivalence, verify_rtl
from .frontend import compile_source
from ..example_history import ROOT as ORIGINAL
from .suite import VARIANTS, cases


class FormatTests(unittest.TestCase):
    def test_dut_is_parsed_without_the_sv_bench(self):
        with TemporaryDirectory() as tmp, patch.object(verify_rtl, "run") as run:
            work = Path(tmp)
            for target, mode in (("v", "-g2001"), ("sv", "-g2012")):
                verify_rtl.write_dut(work, "module M; endmodule", target)
                run.assert_called_with(work, "iverilog", mode, "-tnull", f"dut.{target}")
                self.assertTrue((work / f"dut.{target}").is_file())

    def test_equivalence_reads_two_distinct_outputs(self):
        design = compile_source("module Inc(in a: uint[4], out q: uint[4]) { drive q = a +% 1 }")
        with TemporaryDirectory() as tmp, patch.object(equivalence, "run") as run:
            work = Path(tmp)
            equivalence.compare(work, design, design, "sv", "v")
            script = run.call_args.args[-1]
            self.assertIn("read_verilog -sv a.sv;", script)
            self.assertIn("read_verilog b.v;", script)
            self.assertIn("equiv_status -assert", script)
            self.assertEqual((work / "a.sv").read_text(), design.rtl(target="sv"))
            self.assertEqual((work / "b.v").read_text(), design.rtl(target="v"))

    def test_cross_check_visits_all_specializations(self):
        with patch.object(equivalence, "compare") as compare, patch("builtins.print"):
            check_formats.cross_check(None)
        wanted = []
        for circuit, params, _ in cases():
            for variant in VARIANTS:
                source = ORIGINAL / "examples" / circuit / f"{variant}.xdl"
                design = compile_source(source.read_text(), params)
                wanted.append((design.name, variant, design.params))
        seen = []
        for call in compare.call_args_list:
            _, gold, gate, first, second = call.args
            self.assertIs(gold, gate)
            self.assertEqual((first, second), ("sv", "v"))
            seen.append((gold.name, gold.variant, gold.params))
        self.assertCountEqual(seen, wanted)

    def test_negative_control_rejects_false_pass_and_tool_errors(self):
        failure = verify_rtl.ToolFailure(subprocess.CompletedProcess(["iverilog"], 1, "other error"))
        for outcome, error in ((None, RuntimeError), (failure, verify_rtl.ToolFailure)):
            with patch.object(check_formats, "write_dut", side_effect=[None, outcome]):
                with self.assertRaises(error):
                    check_formats.dialect_control(None)
