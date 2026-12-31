"""Guard the live, cold, lock and constructor evidence against partial replay."""
import gzip
import unittest

from xumi_tools.coverage import decode
from . import ARCHIVE, verify


class Rollback(unittest.TestCase):
    def setUp(self):
        self.data = decode(gzip.decompress(ARCHIVE.read_bytes()))
        self.rows = {row["name"]: row for row in self.data["rows"]}

    def test_coverage(self):
        verify(self.data)
        self.assertEqual(len(self.rows), 34)
        for mode, n in (("original", 105), ("bounded", 28)):
            events = [event[0] for row in self.rows.values() for event in row[mode]]
            self.assertEqual(events.count("+"), n)
            self.assertEqual(events.count("?"), 23)
        self.assertEqual(self.data["inputs"]["probes"], {
            "original": "084cb92a8b02fef85987195b9b14de5f81e2044e072f28e363266087def1f08b",
            "bounded": "421e7a063311abf7689dcf6d10e4553f775df1772bbcaf6f7f0e159599bf791f",
        })

    def test_reject_previous_trial_losing_the_cache_at_timing_failure(self):
        self.rows["conflict_port"]["bounded"] = self.rows["conflict_port"]["original"]
        with self.assertRaisesRegex(ValueError, "wrong construction"):
            verify(self.data)

    def test_reject_skipped_inner_check(self):
        self.rows["child_loop"]["bounded"].remove("?Top.first")
        with self.assertRaisesRegex(ValueError, "wrong construction"):
            verify(self.data)

    def test_reject_parent_cycle_in_place_of_child_cycle(self):
        for mode in ("hot", "cold"):
            self.rows["child_loop"][mode] = self.rows["leaf_loop"][mode]
        with self.assertRaisesRegex(ValueError, "wrong nested failure"):
            verify(self.data)

    def test_reject_missing_first_difference(self):
        self.rows["leaf_mismatch"]["hot"] = self.rows["leaf_fix"]["hot"]
        with self.assertRaisesRegex(ValueError, "leaf_mismatch"):
            verify(self.data)

    def test_reject_discarded_hardware_after_simulation_failure(self):
        self.rows["leaf_shift"]["bounded"] = self.rows["leaf_shift"]["original"]
        with self.assertRaisesRegex(ValueError, "wrong construction"):
            verify(self.data)

    def test_reject_missing_check_when_changing_parent_immediately(self):
        self.rows["direct_port"]["bounded"].clear()
        with self.assertRaisesRegex(ValueError, "wrong construction"):
            verify(self.data)

    def test_reject_changed_lock_or_cache_miss(self):
        self.data["locks"]["candidate"]["states"][0] = "rebuilt"
        with self.assertRaisesRegex(ValueError, "lock or cache"):
            verify(self.data)

    def test_reject_wrong_probe(self):
        self.data["inputs"]["sources"]["bounded"]["src/project.rs"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "marker sources"):
            verify(self.data)
