"""Negative controls for the engine, first mismatch and unsupported-target checks."""

from pathlib import Path
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch

from ..orc.measure import completion
from .check_orc import Check

SAMPLE = b'{"after":{"y":0},"before":null,"sample":1}\n'
ERROR = (b'input.xum:2:9: E_MISMATCH: sample 2 phase=before signal=y expected=1 actual=0 '
         b'inputs={"rst":0} in Probe {} (end column 12)\n')


class OrcChecks(unittest.TestCase):
    check = Check(Path("."), Path("jit"), Path("static"))
    cmd = [check.compiler, "input.xum"]

    def test_silent_fallback_and_wrong_batch_results(self):
        default = CompletedProcess([], 0, SAMPLE + completion("interpreter", 1), b"")
        jit = CompletedProcess([], 0, SAMPLE + completion("orc", 1), b"")
        with patch.object(Check, "run", side_effect=[default, default, jit, jit]) as run:
            self.check.success(self.cmd, 1, SAMPLE, checks=False)
            self.assertEqual(run.call_count, 4)
        for bad in (default, CompletedProcess([], 0, completion("orc", 1), b"")):
            replies = [default, default, jit, bad]
            with patch.object(Check, "run", side_effect=replies), self.assertRaises(ValueError):
                self.check.success(self.cmd, 1, SAMPLE, checks=False)

    def test_fault_needs_the_exact_prefix_and_span(self):
        correct = CompletedProcess([], 1, SAMPLE, ERROR)
        with patch.object(Check, "run", return_value=correct) as run:
            self.check.mismatch(self.cmd, SAMPLE, 2, "before", "y", 1, 0, {"rst": 0})
            self.assertEqual(run.call_count, 4)
        for out, err in ((b"", ERROR), (SAMPLE * 2, ERROR),
                         (SAMPLE, ERROR.replace(b":2:", b":3:")),
                         (SAMPLE, ERROR.replace(b"before", b"after"))):
            replies = [correct] * 3 + [CompletedProcess([], 1, out, err)]
            with patch.object(Check, "run", side_effect=replies), self.assertRaises(ValueError):
                self.check.mismatch(self.cmd, SAMPLE, 2, "before", "y", 1, 0, {"rst": 0})

    def test_unsupported_must_fail_before_output(self):
        for code, out, err in ((1, SAMPLE, b"E_TARGET: only 128 bits\n"),
                               (1, b"", b"E_TARGET: missing ORC support\n"),
                               (1, b"", b"E_INPUT: unknown engine\n"),
                               (0, SAMPLE, b"")):
            reply = CompletedProcess([], code, out, err)
            with patch.object(Check, "run", return_value=reply), self.assertRaises(ValueError):
                self.check.reject(self.cmd, b"128")
