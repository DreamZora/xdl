"""Recompute the checked-in AXI baseline from the independent 8b references."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .__main__ import ARCHIVE, PROFILES, run_case


class Baseline(unittest.TestCase):
    def test_offline_reference_matches_complete_release_archive(self):
        saved = json.loads(ARCHIVE.read_text())
        self.assertTrue(saved["rebuilt"])
        self.assertEqual(saved["engine"], "interpreter")
        self.assertEqual(len(bytes.fromhex(saved["tools"]["xdl_sha256"])), 32)
        self.assertEqual(set(saved["projects"]), set(PROFILES))
        for profile in PROFILES:
            with self.subTest(profile=profile), TemporaryDirectory() as tmp:
                self.assertEqual(run_case(Path(tmp), profile), saved["projects"][profile])
