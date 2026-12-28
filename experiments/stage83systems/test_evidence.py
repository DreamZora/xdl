"""Reject incomplete or mixed evidence before scheduling the long candidate runs."""
import gzip
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage72 import encode
from . import ARCHIVE, check_devices, check_edits, read
from .__main__ import identities


class Inputs(unittest.TestCase):
    def test_repeated_kit(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("preview", "rc1", "one", "two"):
                (root/name).symlink_to(root, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "duplicate installation"):
                identities(root)

    def test_first_error_and_program(self):
        report = read(ARCHIVE/"edit_trials.json.gz")
        old, new = (report["programs"][k] for k in ("baseline", "candidate"))
        check_edits(report, old, new)
        with self.assertRaisesRegex(ValueError, "edit programs"):
            check_edits(report, old, old)
        report["cases"]["B"]["fault"].clear()
        with self.assertRaisesRegex(ValueError, "edit observations"):
            check_edits(report, old, new)

    def test_lost_replay(self):
        report = read(ARCHIVE/"edit_trials.json.gz")
        del report["replay_ns"]["B"]["candidate"]
        with self.assertRaisesRegex(ValueError, "edit times"):
            check_edits(report, report["programs"]["baseline"], report["programs"]["candidate"])

    def test_truncated_devices(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("timing/stage69", "timing/stage69multi", "banked", "forward"):
                (root/name).mkdir(parents=True)
                raw = gzip.decompress((ARCHIVE/(name.replace("/", "-")+".json.gz")).read_bytes())
                (root/name/"results.json").write_bytes(raw)
            binary = read(root/"timing/stage69/results.json")["compiler"]
            check_devices(root, binary)
            path = root/"banked/results.json"
            truncated = read(path)
            del truncated["cases"]["LineTap"]["runs"]["normal"]
            path.write_bytes(encode(truncated))
            with self.assertRaisesRegex(ValueError, "banked"):
                check_devices(root, binary)
