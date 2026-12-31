"""The old name error, an incomplete loop witness or wrong edge must fail."""
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import pipe
from .loops import diagnostic, ring_rows


class Interconnect(unittest.TestCase):
    def test_missing_forward_instance_is_a_failure(self):
        refused = CompletedProcess([], 1, "", "Pipe.xum:6:100: E_NAME: unreadable b.ready_in")
        with TemporaryDirectory() as tmp, patch.object(pipe, "invoke", return_value=refused):
            with self.assertRaisesRegex(ValueError, "E_NAME"):
                pipe.order(Path(tmp), "xumi", "Pipe.xum", "", SimpleNamespace())

    def test_require_complete_loop_diagnostic(self):
        witness = ("Loop.xum:2:28: E_COMB_LOOP: Loop.left.q -> Loop.left.d (Pass.xum:2:15) "
                   "-> Loop.right.q -> Loop.right.d -> Loop.left.q")
        self.assertEqual(diagnostic(CompletedProcess([], 1, "", witness), "Loop"), witness)
        for token in ("E_COMB_LOOP", "Loop.left.d", "Loop.right.q", "Loop.xum:2:28",
                      "Pass.xum:2:15"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                diagnostic(CompletedProcess([], 1, "", witness.replace(token, "")), "Loop")
        for broken in (witness.rsplit(" -> ", 1)[0], witness.replace(
                "Loop.right.q -> Loop.right.d", "Loop.right.d -> Loop.right.q")):
            with self.assertRaises(ValueError):
                diagnostic(CompletedProcess([], 1, "", broken), "Loop")
        for code, out in ((0, ""), (1, "stale")):
            with self.assertRaises(ValueError):
                diagnostic(CompletedProcess([], code, out, witness), "Loop")

    def test_simultaneous_commit_and_second_reset(self):
        rows = ring_rows()
        self.assertEqual([after["value"] for _, after, _ in rows[:8]], [0, 0, 1, 1, 0, 0, 1, 0])
        self.assertEqual(rows[7], (dict(rst=1), dict(value=0), dict(value=1)))
        self.assertEqual([old for _, _, old in rows[1:]], [out for _, out, _ in rows[:-1]])


if __name__ == "__main__":
    unittest.main()
