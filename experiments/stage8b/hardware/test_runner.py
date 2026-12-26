"""The hardware matrix must preserve the 8b.1 stimulus and fail on each replay."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ..storage.__main__ import FAULTS
from ..storage.oracle import Case
from . import runner


class HardwareRunner(unittest.TestCase):
    def test_inputs(self):
        full = runner.inventory(False)
        quick = runner.inventory(True)
        self.assertEqual(len(full), 66 + 8)
        self.assertEqual(len(quick), 5 + 8)
        self.assertEqual(sum(len(rows) for _, _, rows, fault in full.values() if not fault), 12621)
        for name in FAULTS:
            case, edited, rows, diff = full[name]
            self.assertEqual(quick[name], full[name])
            self.assertNotEqual(edited, case.source())
            self.assertIs(rows, full[case.name][2])
            self.assertIsNotNone(diff)
        with patch.object(runner, "cases", return_value=[]), self.assertRaisesRegex(ValueError, "changed"):
            runner.inventory(False)

    def test_x_and_mutation_on_both_paths(self):
        case = Case("read_now", 8, 3)
        rows = case.rows()[:1]
        good = "xxxxxxxx\nxxxxxxxx\n"
        bad = "xxxxxxxx\nxxxx0xxx\n"
        diff = (1, "after", "q", "xxxxxxxx", "xxxx0xxx")
        with TemporaryDirectory() as tmp:
            def check(raw, mapped, expected):
                # Each replay compiles and runs once. Only simulation produces a trace.
                with patch.object(runner, "run", side_effect=["", raw, "", mapped]) as run:
                    runner.replay(Path(tmp), case, rows, "raw.v", expected)
                    self.assertEqual(run.call_count, 4)

            check(good, good, None)
            check(bad, bad, diff)
            for expected in (None, diff):
                with self.assertRaisesRegex(ValueError, "difference"):
                    check(good, bad, expected)
                with self.assertRaisesRegex(ValueError, "difference"):
                    check(bad, good, expected)
            with self.assertRaisesRegex(ValueError, "difference"):
                check(bad, bad, (1, "before", *diff[2:]))
