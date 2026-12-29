"""A replacement attachment or a modified checksum list cannot authenticate itself."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .__main__ import INDEX, KIT, MATERIALS, SUMMARY, sums, verify_assets
from .acceptance import HERE, read
from ..stage72 import digest, encode


class Attachments(unittest.TestCase):
    def fixture(self, root):
        meta = read(HERE / "build.json")["package"]
        report = dict(compiler=meta["compiler"], archives={KIT: meta["sha256"], MATERIALS: "1"*64})
        (root / INDEX).write_bytes(sums(report))
        (root / SUMMARY).write_bytes(encode(report))
        return report

    def test_replacement_and_rewritten_sums(self):
        with TemporaryDirectory() as location:
            root = Path(location)
            report = self.fixture(root)
            (root / KIT).write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "wrong asset"):
                verify_assets(root, report)
            changed = dict(report, archives={**report["archives"], KIT: digest(b"wrong")})
            (root / INDEX).write_bytes(sums(changed))
            (root / SUMMARY).write_bytes(encode(changed))
            with self.assertRaisesRegex(ValueError, "checksums"):
                verify_assets(root, report)

    def test_different_summary(self):
        with TemporaryDirectory() as location:
            root = Path(location)
            report = self.fixture(root)
            (root / SUMMARY).write_bytes(encode(dict(report, compiler="0"*64)))
            with self.assertRaisesRegex(ValueError, "wrong verification"):
                verify_assets(root, report)
