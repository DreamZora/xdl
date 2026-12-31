"""Offline guardrails for the two programs, four failures, and root remapping."""
import gzip
import unittest

from xumi_tools.coverage import decode
from . import ARCHIVE, GATE1, verify


class Recovery(unittest.TestCase):
    def setUp(self):
        self.data = decode(gzip.decompress(ARCHIVE.read_bytes()))
        self.rows = {r["name"]: r for r in self.data["rows"]}

    def test_complete(self):
        verify(self.data)
        self.assertEqual(len(self.rows), 23)
        self.assertEqual(self.data["inputs"]["probes"], {
            "original": "084cb92a8b02fef85987195b9b14de5f81e2044e072f28e363266087def1f08b",
            "imported": "1fa4763e4fede0c1dac4a4b2fcbf6cafbfa31ed814bb6666a25b385da0814db1",
        })

    def test_instrumentation(self):
        self.data["inputs"]["sources"]["imported"]["src/project.rs"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "instrumentation"):
            verify(self.data)

    def test_discarded_summary_and_early_failure_are_distinct(self):
        self.rows["loop_port"]["imported"] = self.rows["wrong_pin_port"]["imported"]
        with self.assertRaisesRegex(ValueError, "wrong summary"):
            verify(self.data)

    def test_same_timing_error_different_checks(self):
        self.assertEqual(self.rows["conflict"]["hot"], self.rows["port_conflict"]["hot"])
        self.rows["port_conflict"]["imported"].clear()
        with self.assertRaisesRegex(ValueError, "wrong summary"):
            verify(self.data)

    def test_repair_did_not_rebuild_the_project(self):
        self.rows["conflict_repair"]["hot"] = self.rows["initial"]["hot"]
        with self.assertRaisesRegex(ValueError, "hot/cold"):
            verify(self.data)

    def test_reject_unnecessary_reconstruction_of_unchanged_gate(self):
        self.assertNotIn("+" + GATE1, self.rows["restore_one"]["imported"])
        self.rows["restore_one"]["imported"] = self.rows["restore_one"]["original"]
        with self.assertRaisesRegex(ValueError, "wrong summary"):
            verify(self.data)

    def test_wrong_specialization_under_the_same_root_name(self):
        self.rows["switch_one"]["hot"] = self.rows["promote_two"]["hot"]
        with self.assertRaisesRegex(ValueError, "wrong remapped layer"):
            verify(self.data)
