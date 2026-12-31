"""Review the exact output, rejection class and first error of each archived case."""
import gzip
import json
import unittest

from . import HERE, WIDE, blink_source
from .__main__ import digest, validate


class Edge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = gzip.decompress((HERE / "results.json.gz").read_bytes())
        cls.data = json.loads(cls.raw)

    def test_paired_runs(self):
        self.assertEqual(digest(self.raw), "cdf6e26dc8360b8dc2c0eac8bcc3a7452f2a06a394dc6db1a592485e262cac65")
        base = "f80900b27a85405414ee22946a18decbda7a644a520cfee40e2d9e0486516096"
        trial = "9edb3117a24d28a4525138660ae4ba1882ba4117456ee02d3b5694076dd0288b"
        self.assertEqual(self.data["programs"], [base, trial])
        self.assertEqual(self.data["source"], digest(blink_source()))
        self.assertEqual(self.data["failed"], [])
        self.assertEqual(len(self.data["outputs"]), 8)
        self.assertEqual(digest(self.raw.replace(trial.encode(), base.encode())),
                         "c65b35aab5a1070727b36d767587a21b19c6c06bafa948412fe6f8e4d498eb4a")

    def test_expected(self):
        self.assertEqual(len(self.data["cases"]), 86)
        for mode in ("map", "netmap"):
            rows = {name: row for key, row in self.data["cases"].items()
                    for m, name in [key.split("/")] if m == mode}
            self.assertEqual(len(rows), 43)
            self.assertEqual({name for name, row in rows.items() if not row["result"][0]},
                             {"raw", "equivalent", "wide", "wide_escape"})
            self.assertEqual(rows["raw"]["input"], self.data["outputs"][mode + "-8"])
            self.assertEqual(rows["wide"]["input"], self.data["outputs"][f"{mode}-{WIDE}"])
            for name, row in rows.items():
                self.assertTrue(validate(row["result"], row["expected"]), (mode, name))
            for kind in ("list", "object"):
                self.assertIn("recursion limit", rows[kind + "128_scalar"]["result"][2])
                self.assertIn("mismatch in format", rows[kind + "128_empty"]["result"][2])
            self.assertIn("expected value", rows["duplicate_syntax"]["result"][2])
            for name in ("reserved", "escaped_reserved", "negative_zero"):
                self.assertIn("mismatch in definitions", rows[name]["result"][2])
