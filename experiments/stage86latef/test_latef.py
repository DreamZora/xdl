"""Detect stale or skipped transfers, wrong path identities and lost checks."""
import gzip
import unittest

from xumi_tools.coverage import decode
from . import ARCHIVE, verify


class LateTransfer(unittest.TestCase):
    def setUp(self):
        self.data = decode(gzip.decompress(ARCHIVE.read_bytes()))
        self.rows = {r["name"]: r for r in self.data["rows"]}

    def test_complete(self):
        verify(self.data)
        self.assertEqual((len(self.data["rollback"]), len(self.rows)), (34, 25))
        for version, builds in (("rc2", 68), ("bounded", 29), ("first", 29)):
            events = [s[0] for r in self.rows.values() for s in r[version]]
            self.assertEqual((events.count("+"), events.count("?")), (builds, 29))
        self.assertEqual(self.data["inputs"]["probes"]["first"],
                         "cbec27dbfa1faee04048cf90e375c77e1725d53c9ec6cbf1b6396e1735546196")

    def test_reject_loss_of_sibling_at_publication(self):
        self.rows["restore"]["first"].insert(0, "+Gate$K$3")
        with self.assertRaisesRegex(ValueError, "wrong transfers"):
            verify(self.data)

    def test_reject_skipped_inner_check_on_bad_port(self):
        self.rows["bad_pin"]["first"].clear()
        with self.assertRaisesRegex(ValueError, "wrong transfers"):
            verify(self.data)

    def test_reject_cross_key_response(self):
        for key in ("hot", "cold"):
            self.rows["right"][key] = self.rows["left"][key]
        with self.assertRaisesRegex(ValueError, "wrong cold definitions"):
            verify(self.data)

    def test_reject_stale_gate_path_in_error(self):
        for key in ("hot", "cold"):
            self.rows["right_loop"][key] = self.rows["failed_restore"][key]
        with self.assertRaisesRegex(ValueError, "wrong error location"):
            verify(self.data)

    def test_reject_reuse_after_lifting_child_to_root(self):
        self.rows["return"]["first"].remove("+Gate$K$3")
        with self.assertRaisesRegex(ValueError, "wrong transfers"):
            verify(self.data)

    def test_reject_earlier_failed_restore_publishing_new_summary(self):
        self.rows["restore"]["first"].remove("+Nest")
        with self.assertRaisesRegex(ValueError, "wrong transfers"):
            verify(self.data)

    def test_reject_lost_rollback_or_lock_result(self):
        self.data["locks"]["first"]["states"][0] = "rebuilt"
        with self.assertRaisesRegex(ValueError, "lock publication"):
            verify(self.data)

    def test_reject_changed_probe(self):
        self.data["inputs"]["sources"]["first"]["src/vectors.rs"] = "0"*64
        with self.assertRaisesRegex(ValueError, "wrong probe source"):
            verify(self.data)
