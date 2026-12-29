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
