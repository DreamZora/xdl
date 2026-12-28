import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .review import review


class Reference(unittest.TestCase):
    def setUp(self):
        here = Path(__file__).parent
        self.record = json.loads((here / "rc1.json").read_bytes())
        self.receipts = here.parent / "stage77/rc1"

    def test_inventory(self):
        review(self.record, self.receipts)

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
