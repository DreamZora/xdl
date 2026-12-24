from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .runner import Compiler


class CompilerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.path = self.work / "fake"
        self.compiler = Compiler(self.path)

    def invoke(self, script, **options):
        self.path.write_text("#!/bin/sh\n" + script + "\n")
        self.path.chmod(0o755)
        return self.compiler.invoke(self.work, "invalid", {}, "v", **options)

    def test_empty_or_missing_artifact(self):
        for script in ("exit 0", ': > "$5"'):
            with self.assertRaisesRegex(ValueError, "missing or empty"):
                self.invoke(script)

    def test_stale_artifact(self):
        (self.work / "dut.v").write_text("module Old(); endmodule")
        with self.assertRaisesRegex(ValueError, "stale"):
            self.invoke("exit 0")

    def test_exit_after_success_marker(self):
        with self.assertRaisesRegex(RuntimeError, "exit 1"):
            self.invoke('echo PASS; echo "module Wrong(); endmodule" > "$5"; exit 1')

    def test_diagnostic_requires_failure_location_and_no_artifact(self):
        diag = 'echo "$1:1:1: E_PARAM" >&2; '
        for script in (diag + "exit 0", "echo E_PARAM >&2; exit 1",
                       diag + ': > "$5"; exit 1'):
            with self.assertRaises(ValueError):
                self.invoke(script, error="E_PARAM")

    def test_missing_candidate_never_falls_back(self):
        with self.assertRaises(FileNotFoundError):
            self.compiler.invoke(self.work, "invalid", {}, "v")
