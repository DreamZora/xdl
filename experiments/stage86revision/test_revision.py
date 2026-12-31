"""Detect missing controls, wrong first failures, stale outputs and false cache hits."""
import gzip
import unittest

from xumi_tools.coverage import decode
from ..stage86edits import sha, wire
from . import ARCHIVE
from .verify import verify


class Revision(unittest.TestCase):
    def setUp(self):
        self.data = decode(gzip.decompress(ARCHIVE.read_bytes()))
        self.rows = {row["label"]: row for group in self.data["suites"].values() for row in group}

    def test_complete(self):
        self.assertEqual(len(self.rows), 160)
        verify(self.data)

    def test_wrong_compiler(self):
        self.data["compilers"]["candidate"] = self.data["compilers"]["rc2"]
        with self.assertRaisesRegex(ValueError, "wrong compiler"):
            verify(self.data)

    def test_lost_parameter_group(self):
        del self.data["suites"]["edits"][25:50]
        with self.assertRaisesRegex(ValueError, "wrong order"):
            verify(self.data)

    def test_leaf_error_reported_before_header_conflict(self):
        for mode in ("hot", "cold"):
            self.rows["conflict_reverse"][mode] = self.rows["bad_body"][mode]
        with self.assertRaisesRegex(ValueError, "wrong first error conflict_reverse"):
            verify(self.data)

    def test_warm_recovery_drops_checked_definitions(self):
        self.rows["restore"]["hot"] = self.rows["restore"]["cold"]
        with self.assertRaisesRegex(ValueError, "reuse restore"):
            verify(self.data)

    def test_both_modes_keep_stale_polarity(self):
        for mode in ("hot", "cold"):
            self.rows["negate_again"][mode] = self.rows["restore"][mode]
        with self.assertRaisesRegex(ValueError, "wrong polarity negate_again"):
            verify(self.data)

    def test_wrong_route_even_if_error_and_source_match(self):
        row = self.rows["0/both_loop"]
        message = decode(self.data["replies"][row["hot"]])
        message["diagnostic"]["message"] = "shortened"
        raw = wire(message)
        row["hot"] = row["cold"] = sha(raw)
        self.data["replies"][sha(raw)] = raw.decode()
        with self.assertRaisesRegex(ValueError, "wrong edits hot stream"):
            verify(self.data)
