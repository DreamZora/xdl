"""Check trial accounting and fault detection without supplying corrected answers."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ...syntax.dump_ir import module_ir
from ...syntax.frontend import compile_source
from . import __main__ as grader
from .cases import TASKS, starter


class TrialGradeTests(unittest.TestCase):
    def test_budget_compile_and_interface_fail_before_execution(self):
        cases = [
            (None, "not_run"),
            ("\n" * 33, "budget"),
            (starter("diagnostic_borrow"), "compile"),
            (starter("behavior_distance"), "interface"),
        ]
        for text, status in cases:
            row = grader.grade("diagnostic_borrow", text, "rtl")
            self.assertEqual(row["status"], status)
            self.assertFalse(row["compiled"])
            self.assertEqual(row["passed_samples"], 0)

    def test_missing_drafts_and_one_repair(self):
        with TemporaryDirectory() as folder:
            first = Path(folder) / "diagnostic_borrow.1.xdl"
            first.write_text(starter("diagnostic_borrow"))
            report = grader.replay(Path(folder), "rtl", None)
        self.assertEqual(report["total"], len(TASKS))
        self.assertEqual(report["first_pass"], 0)
        self.assertEqual(report["final_pass"], 0)
        self.assertEqual([r["status"] for r in report["tasks"]["diagnostic_borrow"]],
                         ["compile", "not_run"])
        self.assertEqual(len(report["tasks"]["generate_blend"]), 1)

    def test_wrong_clock_or_wrong_default(self):
        text = starter("behavior_fork")
        for source, width in [(text.replace("rising", "falling"), 1),
                              (text.replace("pos = 8", "pos = 16"), 8)]:
            row = grader.grade("behavior_fork", source, "rtl")
            self.assertEqual((row["status"], row["width"]), ("interface", width))

    def test_partial_trace_or_nonzero_exit_never_pass(self):
        source = starter("behavior_distance")
        for code in (0, 1):
            def fake(binary, work, width, flag, argument, **kwargs):
                if flag == "--emit":
                    ir = module_ir(compile_source(source, {"W": width}), "input.xdl")
                    return subprocess.CompletedProcess([], 0, json.dumps(ir), "")
                return subprocess.CompletedProcess([], code, '{"status":"ok"}\n', "")

            with patch.object(grader, "invoke", side_effect=fake):
                row = grader.grade("behavior_distance", source, "sim", Path("unused"))
            self.assertEqual(row["status"], "tool_error")
            self.assertEqual(row["passed_samples"], 0)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "requires Icarus")
    def test_reference_first_difference(self):
        for task, prefix in [("behavior_distance", "sample 2: less="),
                             ("behavior_fork", "sample 4: ready_in=")]:
            row = grader.grade(task, starter(task), "rtl")
            self.assertEqual((row["status"], row["width"]), ("behavior", 1))
            self.assertTrue(row["compiled"])
            self.assertTrue(row["detail"].startswith(prefix))
