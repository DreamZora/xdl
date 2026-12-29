import gzip
import json
import unittest

from . import HERE
from .edits import review


class Edits(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(gzip.decompress((HERE / "edits.json.gz").read_bytes()))

    def test_frozen_workload(self):
        result = review(self.data)
        self.assertTrue(result["edit_pass"])
        self.assertTrue(result["n4b_within_noise"])
        self.assertEqual(sum(len(s["gains"]) for s in result["edits"]), 24)

    def test_release_profile_is_tied_to_its_program(self):
        data = json.loads(gzip.decompress((HERE / "production-edits.json.gz").read_bytes()))
        result = review(data, production=True)
        self.assertTrue(result["edit_pass"])
        self.assertTrue(result["n4b_within_noise"])
        self.assertCountEqual(
            [(e["cpu"], e["system"]) for e in result["edits"]],
            [(cpu, system) for cpu in (10, 12) for system in ("n4b", "r6c")],
        )
        for rows, production in ((self.data, True), (data, False)):
            with self.assertRaises(ValueError):
                review(rows, production=production)

    def test_reject_old_program(self):
        self.data[1]["programs"]["B"] = self.data[1]["programs"]["A"]
        with self.assertRaisesRegex(ValueError, "wrong binary"):
            review(self.data)

    def test_reject_changed_reply(self):
        self.data[0]["systems"]["n4b"]["rows"][-1]["response"] = "wrong"
        with self.assertRaisesRegex(ValueError, "changed behavior"):
            review(self.data)

    def test_first_error_is_independent(self):
        for row in self.data[0]["systems"]["n4b"]["rows"]:
            if row["label"] == "B" and row["step"] == "error":
                row["cpu_ns"] *= 2
        result = review(self.data)
        self.assertFalse(result["n4b_within_noise"])
        self.assertTrue(result["edit_pass"])
