"""A replacement attachment or a modified checksum list cannot authenticate itself."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .__main__ import (INDEX, KIT, MATERIALS, SUMMARY, first_attempts, library,
                       library_scope, sums, systems, tools, verify_assets)
from .acceptance import HERE, read
from ..stage72 import digest, encode


class Attachments(unittest.TestCase):
    def test_parameters_cannot_silently_expand_or_disappear(self):
        catalog = read(library.HERE / "catalog.json")["components"]
        self.assertEqual(library_scope(catalog)["trial"], 42)
        catalog["std.flow.XStored"]["scope"].pop()
        with self.assertRaisesRegex(ValueError, "library scope"):
            library_scope(catalog)

    def test_failed_attempts_stay_separate_from_the_successful_replays(self):
        meta = read(HERE / "build.json")["package"]
        mcu = read(systems.HERE / "first-attempt.json")
        routed = read(tools.HERE / "timeout.json")
        first_attempts(meta, mcu, routed)
        for a, b in [(dict(mcu, accepted=True), routed), (mcu, dict(routed, complete=True))]:
            with self.assertRaisesRegex(ValueError, "timeout history"):
                first_attempts(meta, a, b)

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
