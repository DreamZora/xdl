"""Protect exact coverage, provenance and the measured cache boundaries."""
import gzip
import json
import unittest

from . import HERE
from .check import verify


class Import(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(gzip.decompress((HERE/"checks.json.gz").read_bytes()))

    def test_complete(self):
        result = verify(self.data)
        self.assertEqual(sum(map(len, result.values())), 15)
        self.assertFalse(any(row["risk"] for group in result.values() for row in group.values()))

    def test_no_skipped_parent(self):
        self.data["counts"]["imported"]["r6c"]["again_leaf"]["markers"].pop()
        with self.assertRaises(ValueError):
            verify(self.data)

    def test_no_missing_peak_or_recovery(self):
        self.data["continuous"]["cases"]["parameter/512"]["runs"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete runs"):
            verify(self.data)
        self.data["edges"]["history"].pop()
        with self.assertRaisesRegex(ValueError, "diagnostic"):
            verify(self.data)

    def test_merged_labels_cannot_hide_a_missing_process(self):
        for group, key in (("fanout", "512"), ("continuous", "parameter/512")):
            with self.subTest(group=group):
                runs = self.data[group]["cases"][key]["runs"]
                a = runs.pop(0)
                runs[0]["label"] = a["label"] + runs[0]["label"]
                with self.assertRaisesRegex(ValueError, "order|incomplete runs"):
                    verify(self.data)
                runs[0]["label"] = "R"
                runs.insert(0, a)

    def test_measurements_still_expose_early_sibling_eviction(self):
        from ..stage86reuse.__main__ import verify as windows
        from . import PATCH

        report = windows(HERE/"results", patch=PATCH)
        self.assertFalse(report["passed"])
        for window in report["windows"]:
            r6c = window["systems"]["r6c"]
            self.assertEqual(set(r6c["gains"]), {"port", "port_back", "image", "image_back"})
            self.assertTrue(window["systems"]["n4b"]["passed"])
