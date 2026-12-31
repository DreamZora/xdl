import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from xumi_tools.verify.formal import Interface, Unknown, model, program

COMPILER = os.getenv("XUMI_COMPILER", "target/release/xumi")
TOP = Interface("X", {"a": 1}, {"out": 1})
UNSAT = "SAT proof finished - no model found: SUCCESS!\n"
SAT = "SAT proof finished - model found: FAIL!\n"
ROWS = "\\a 0 0 0\n\\xumi_failed 1 1 1\n"


class ParserTests(unittest.TestCase):
    def test_model(self):
        self.assertIsNone(model(UNSAT, TOP, 1, "xumi_failed"))
        self.assertEqual(model(SAT + ROWS, TOP, 1, "xumi_failed"), [{"a": 0}])

    def test_invalid_verdict_or_trace(self):
        for log in ["", SAT, UNSAT + SAT, SAT + ROWS * 2,
                    SAT + ROWS.replace("0 0 0", "0 0 x"), SAT + ROWS.replace("1 1 1", "0 0 0")]:
            with self.subTest(log=log), self.assertRaises(RuntimeError):
                model(log, TOP, 1, "xumi_failed")
        with self.assertRaises(TimeoutError):
            model("SAT solving finished - timeout!\n", TOP, 1, "xumi_failed")
        with self.assertRaises(Unknown):
            model("SAT proof finished - UNKNOWN\n", TOP, 1, "xumi_failed")

    def test_reset_only_at_start(self):
        sequential = Interface("X", {"rst": 1, "clk": 1}, {"out": 1}, "clk", "rst")
        script = program(sequential, "gates", [2, 3])
        self.assertEqual(script.count("-set-at 1 rst 1 -prove-skip 1"), 6)
        self.assertNotIn("-set-init", script)
        self.assertNotIn("-set-at 2", script)
        self.assertNotIn("-seq", program(TOP, "sv", [1]))


@unittest.skipUnless(shutil.which(COMPILER) and shutil.which("yosys"), "need Xumi and Yosys")
class ToolTests(unittest.TestCase):
    def check_cli(self, source, spec, code, status, *options):
        result = subprocess.run([sys.executable, "-m", "xumi_tools.verify",
                                 "--compiler", COMPILER, source, "--spec",
                                 Path(__file__).with_name(spec + ".v"), *options],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, code, result)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], status)
        return report

    def test_all_inputs(self):
        report = self.check_cli("examples/adder/next.xum", "Adder", 0, "proved")
        self.assertEqual(report["checks"]["activation"]["inputs"][0]["cin"], 1)

    def test_shallow_bound(self):
        report = self.check_cli("examples/elastic/next.xum", "Elastic", 3,
                                "uncovered", "--depth", "2")
        self.assertEqual(report["checks"]["equivalence"]["status"], "bounded")
        self.assertEqual(report["checks"]["activation"]["status"], "not_reached")

    def test_unsupported(self):
        # Yosys accepts some width changes by resizing ports. The checker must reject.
        report = self.check_cli("examples/adder/next.xum", "Adder", 2, "error", "-P", "W=7")
        self.assertIn("interface mismatch", report["error"])
        self.check_cli("examples/storage/ram.xum", "Adder", 2, "error")
        self.check_cli("examples/adder/next.xum", "Adder", 2, "error", "--yosys", "false")
