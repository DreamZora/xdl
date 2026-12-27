"""A zero process status can accompany a real diagnostic or no report."""

from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from experiments.syntax.verify_rtl import run
from . import ERROR


class Counterexamples(unittest.TestCase):
    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "requires Icarus")
    def test_error_and_pass_together(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "tb.v").write_text(ERROR)
            run(path, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "tb.v")
            output = run(path, "vvp", "sim")
            self.assertIn("ERROR: tb.v:", output)
            self.assertIn("PASS", output.splitlines())

    @unittest.skipUnless(shutil.which("yosys"), "requires Yosys")
    def test_stale_output_survives_omitted_export(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            report = path / "cells.json"
            report.write_bytes(b"old report")
            run(path, "yosys", "-q", "-p", "check -assert")
            self.assertEqual(report.read_bytes(), b"old report")
