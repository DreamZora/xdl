"""Check the two stages of recording: path selection and exclusive publication."""

from argparse import ArgumentTypeError
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .evidence_output import new_report, save_report


class ReportOutput(unittest.TestCase):
    def test_competing_runs_preserve_the_first_and_can_retry(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "replay.json"
            first, second = new_report(str(path)), new_report(str(path))
            self.assertFalse(path.exists())
            save_report(first, '{"pass": true}\n')
            with self.assertRaises(FileExistsError):
                save_report(second, '{"pass": false}\n')
            with self.assertRaisesRegex(ArgumentTypeError, "already exists"):
                new_report(str(path))
            other = new_report(str(path.with_name("retry.json")))
            save_report(other, '{"pass": false}\n')
            self.assertEqual(path.read_bytes(), b'{"pass": true}\n')
            self.assertEqual(other.read_bytes(), b'{"pass": false}\n')

    def test_reject_dangling_link_and_absent_parent_before_replay(self):
        with TemporaryDirectory() as folder:
            link = Path(folder) / "latest.json"
            link.symlink_to("missing.json")
            with self.assertRaisesRegex(ArgumentTypeError, "already exists"):
                new_report(str(link))
            with self.assertRaisesRegex(ArgumentTypeError, "missing report directory"):
                new_report(str(link.parent / "missing/replay.json"))
