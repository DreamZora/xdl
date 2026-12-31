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

    def test_location_and_number_match_complete_tokens(self):
        from unittest.mock import Mock
        from .runner import diagnostic
        fake = Mock()
        for error in ("tmp0/input.xum:11:140: E_PARAM: W=0", "tmp0/input.xum:1:14: E_PARAM: W=10"):
            fake.invoke.return_value = (error, 0)
            with self.assertRaises(ValueError):
                diagnostic(fake, "", {}, "E_PARAM", ["1:14", "W", "0"])

    def test_incomplete_fault_table_cannot_reduce_inventory(self):
        from unittest.mock import patch
        from . import __main__ as cli
        with patch.dict(cli.FAULTS):
            del cli.FAULTS["Fifo2"]
            with self.assertRaisesRegex(ValueError, "fault coverage"):
                cli.run(self.compiler, cli.load_cases(), ("sv", "v"), None)
