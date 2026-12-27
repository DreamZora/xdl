"""Offline verification of the paired runs and failure records."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from .__main__ import verify


class PairedMeasurement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(Path(__file__).with_name("results.json").read_bytes())

    def test_paired_archive(self):
        verify(self.report)
        self.assertEqual(self.report["rounds"], 20)
        rows = self.report["steps"].values()
        self.assertEqual(sum(len(row.get("hits", [])) for row in rows), 16)
        self.assertEqual(sum(len(row.get("rebuilt", [])) for row in rows), 14)
        self.assertEqual(sum("code" in row for row in rows), 3)

    def test_invalid_counter_samples_and_mismatch(self):
        for step, key, bad in [("implementation", "hits", ["low"]),
                               ("unused", "cold_us", {"p50": 0, "p95": 0}),
                               ("restore", "samples", []),
                               ("wrong_vectors", "code", "E_IMPORT")]:
            with self.subTest(step=step):
                report = deepcopy(self.report)
                report["steps"][step][key] = bad
                with self.assertRaises(ValueError):
                    verify(report)
