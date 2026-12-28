"""Frozen sites, independent routing, and negative floorplan controls."""
from copy import deepcopy
import unittest

from .fixed import archive, verify


class Placement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.reports = archive()

    def test_fixed_and_unconstrained(self):
        for key, case in self.data["cases"].items():
            self.assertEqual(len(case["packed"]), 1)
            fixed = [r for label, r in case["runs"].items() if label.startswith("fixed/")]
            free = [r for label, r in case["runs"].items() if label.startswith("free/")]
            self.assertEqual(len({r["asc"] for r in fixed}), 5)
            self.assertTrue(all(r["slack_ps"] > 0 and r["exit_code"] == 0 for r in fixed))
            self.assertEqual(sum(r["exit_code"] == 0 for r in free), 4 if key == "explicit/2/recover" else 0)

    def test_reject_displaced_sites(self):
        key = "folded/1/rtlil"
        reports = deepcopy(self.reports)
        sites = reports[key]["fixed/71"]["sites"]
        a, b = list(sites)[:2]
        sites[a], sites[b] = sites[b], sites[a]
        with self.assertRaisesRegex(ValueError, "placement mismatch"):
            verify(self.data, reports)
