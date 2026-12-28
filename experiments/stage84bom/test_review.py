import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import digest
from .review import review


class Reference(unittest.TestCase):
    def setUp(self):
        here = Path(__file__).parent
        self.record = json.loads((here / "rc1.json").read_bytes())
        self.receipts = here.parent / "stage77/rc1"

    def test_inventory(self):
        review(self.record, self.receipts)

    def test_candidate_delta(self):
        here = Path(__file__).parent
        baseline = (here / "rc1.json").read_bytes()
        candidate = (here / "rc2.json").read_bytes()
        self.assertEqual(digest(baseline), "2fb3b11315513cf6434904e2a0b7798b2bef7736bb52190d74b97514fff4ae27")
        self.assertEqual(digest(candidate), "606086c7a6e3ea8a58ad9812879aa99b05412740dfe6080ee35a425ebcd35a4b")
        current = json.loads(candidate)
        review(current, here.parent / "stage83build/rc2")
        old_files = self.record["delivery"]["files"]
        new_files = current["delivery"]["files"]
        self.assertEqual(set(old_files), set(new_files))
        self.assertEqual({name for name in old_files if old_files[name] != new_files[name]},
                         {"CHANGES.md", "LIBRARIES.md", "START.md", "SUPPORT.md",
                          "manifest.json", "release.json", "stdlib/trial/XMaskMerge.xdl", "xdl"})
        self.assertEqual(self.record["materials"], current["materials"])
        def identity(report, group):
            return {name: dict(row, sections=bool(row["sections"]))
                    for name, row in report["link"][group].items()}

        for group in ("cargo", "rust_runtime", "system"):
            self.assertEqual(identity(self.record, group), identity(current, group))

    def test_stale_f45_receipt(self):
        with TemporaryDirectory() as folder:
            stale = Path(folder)
            (stale / "unified.json").write_bytes((self.receipts / "unified.json").read_bytes())
            (stale / "f45.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "stale F45"):
                review(self.record, stale)

    def test_substituted_binary(self):
        self.record["link"]["binary_sha256"] = "ab" * 32
        with self.assertRaisesRegex(ValueError, "delivery"):
            review(self.record, self.receipts)

    def test_changed_declaration(self):
        self.record["link"]["cargo"]["unicode-ident@1.0.27"]["license"] = "MIT"
        with self.assertRaisesRegex(ValueError, "dependency"):
            review(self.record, self.receipts)

    def test_missing_runtime_notice(self):
        del self.record["materials"]["system/libc6-dev:amd64/copyright"]
        with self.assertRaisesRegex(ValueError, "libc6-dev"):
            review(self.record, self.receipts)

    def test_host_artifact_misattributed(self):
        self.record["link"]["cargo"]["serde_derive@1.0.230"]["sections"] = 1
        with self.assertRaisesRegex(ValueError, "serde_derive"):
            review(self.record, self.receipts)
