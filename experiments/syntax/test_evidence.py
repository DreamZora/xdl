"""A passing result needs all planned stimuli and a completed tool run."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import check, equivalence, suite
from .frontend import compile_source
from .verify_rtl import ToolFailure, run


class EvidenceTests(unittest.TestCase):
    def test_comparison_inventory(self):
        expected = [(c, {}) for c in (
            "adder", "alu", "arbiter", "blink", "counter", "detect101", "edge_detect",
            "elastic", "encoder", "fifo2", "mux", "pipeline", "pwm", "shift",
        )]
        for circuits, widths in (
            (("adder", "alu", "mux"), (1, 2)),
            (("counter", "shift", "pwm"), (1,)),
            (("elastic", "fifo2", "pipeline"), (1, 17)),
        ):
            expected.extend((c, {"W": w}) for c in circuits for w in widths)
        expected.extend(("blink", {"CLK_HZ": clk, "BLINK_HZ": 3})
                        for clk in (6, 12, 18, 30, 48, 54, 25769803794))
        self.assertCountEqual([(c, p) for c, p, _ in suite.cases()], expected)

    def test_missing_vectors(self):
        with patch.object(suite, "GROUPS", ()), self.assertRaisesRegex(SystemExit, "empty"):
            list(suite.cases())
        with patch.object(suite, "GROUPS", suite.GROUPS[:-1]):
            with self.assertRaisesRegex(SystemExit, "missing default cases.*fifo2"):
                list(suite.cases())

    def test_failed_process_printing_pass(self):
        for code in (1, 124):
            with self.assertRaises(ToolFailure) as failure:
                run(None, sys.executable, "-c", f"print('PASS'); raise SystemExit({code})")
            self.assertEqual(failure.exception.code, code)

    def test_no_completion_marker(self):
        design = compile_source("module M(in a: bit, out q: bit) { drive q = a }")
        with TemporaryDirectory() as work, patch.object(check, "run", return_value=""):
            with self.assertRaisesRegex(RuntimeError, "stopped"):
                check.simulate(Path(work), design, [({"a": 1}, {"q": 1})])

    def test_timeout_does_not_validate_negative_control(self):
        expired = subprocess.TimeoutExpired(["yosys"], 30)
        result = subprocess.CompletedProcess(["yosys"], 124, "unproven $equiv\nSUCCESS")
        for error in (expired, ToolFailure(result)):
            with patch.object(equivalence, "compare", side_effect=error):
                with self.assertRaises(type(error)):
                    equivalence.negative_control(None)
