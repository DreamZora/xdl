"""Manifest and independent DUT-checking regressions for stage 5."""

from dataclasses import replace
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import oracle
from ..syntax.verify_rtl import ToolFailure


class InventoryTests(unittest.TestCase):
    def test_inventory(self):
        cases = oracle.load_cases()
        self.assertEqual(len(cases), 15)
        for top, count, total in (("Adder", 4, 162), ("Blink", 8, 378), ("Fifo2", 3, 576)):
            items = [case for case in cases if case.top == top]
            self.assertEqual(len(items), count)
            self.assertEqual(sum(len(case.vectors) for case in items), total)
            self.assertEqual(sum(not case.params for case in items), 1)
            self.assertTrue(all(case.source.is_absolute() for case in items))

    def test_manifest_must_match_independent_reference(self):
        text = oracle.MANIFEST.read_text()
        rows = text.splitlines(keepends=True)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "cases.csv"
            for change, data in (
                ("missing", "".join(rows[:-1])),
                ("duplicate", text + rows[1]),
                ("replace", text.replace(rows[1], rows[2])),
                ("source", text.replace("adder/next", "adder/step", 1)),
                ("top", text.replace("Adder", "ADDER", 1)),
                ("default", text.replace("Adder,,,,72", "Adder,,,8,72")),
                ("count", text.replace("65,50", "65,49")),
                ("header", text.replace("CLK_HZ,BLINK_HZ", "BLINK_HZ,CLK_HZ")),
            ):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    path.write_text(data)
                    oracle.load_cases(path)

    def test_changed_expectation_with_same_length(self):
        vectors = oracle.measure_backends.vectors("Adder")
        vectors[0][1]["carry"] ^= 1
        with patch.object(oracle.measure_backends, "vectors", return_value=vectors):
            with self.assertRaisesRegex(ValueError, "reference vectors changed"):
                oracle.load_cases()


@unittest.skipUnless(all(shutil.which(t) for t in ("iverilog", "vvp", "yosys")),
                     "requires Icarus and Yosys")
class ExternalTests(unittest.TestCase):
    dut = """module Sum(input a, input b, input cin, output sum_out, output carry);
assign {carry, sum_out} = a + b + cin;
endmodule
"""

    def run_adder(self, source, *, fault=False):
        example = next(c for c in oracle.load_cases()
                       if c.top == "Adder" and c.params == {"W": 1})
        with TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "dut.v").write_text(source)
            return oracle.validate(work, replace(example, top="Sum"), "v", fault=fault)

    def test_renamed_design(self):
        with patch.object(oracle.check, "compile_source", side_effect=AssertionError):
            result = self.run_adder(self.dut)
        self.assertGreater(result["cells"], 0)
        self.assertEqual(result["dffs"], 0)
        self.assertFalse(result["seeded"])

    def test_padded_input_detected_despite_passing_vectors(self):
        with self.assertRaisesRegex(ValueError, "expected ports"):
            self.run_adder(self.dut.replace("input a", "input [1:0] a"))

    def test_fault_must_fail_in_simulation(self):
        with self.assertRaises(ToolFailure) as failure:
            self.run_adder(self.dut.replace("+ cin", "+ 0"), fault=True)
        self.assertEqual(failure.exception.tool, "vvp")
        self.assertIn("sample 2: sum_out=0 expected_sum_out=1", str(failure.exception))

    def test_verilog_rejects_systemverilog_before_loading_bench(self):
        with self.assertRaises(ToolFailure) as failure:
            self.run_adder(self.dut.replace("input a", "input logic a"))
        self.assertEqual(failure.exception.tool, "iverilog")

    def test_async_reset_cannot_pass_by_matching_only_after_edges(self):
        case = next(c for c in oracle.load_cases() if c.params.get("CLK_HZ") == 18)
        source = """module Blink(input clk, input rst, output reg led);
reg [1:0] count;
always @(posedge clk or posedge rst)
    if (rst) begin count <= 0; led <= 0; end
    else if (count == 2) begin count <= 0; led <= !led; end
    else count <= count + 1;
endmodule
"""
        with TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "dut.v").write_text(source)
            with self.assertRaisesRegex(ToolFailure, "before edge 23"):
                oracle.validate(work, case, "v")
