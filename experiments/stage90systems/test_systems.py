"""Keep evidence of held replies and actual process identity, including errors."""
import gzip
import json
from hashlib import sha256
import unittest

from .review import HERE, check, review


class Systems(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = gzip.decompress((HERE / "rc2/r6c-10.json.gz").read_bytes())

    def test_recorded_runs(self):
        # Source identity for ac545ff7. Later editor changes need a separate run.
        sources = json.loads(self.raw)["sources"]
        self.assertEqual(sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest(),
                         "3c1a2cf4aaf08d4f2084cb3d6f05582d5211f6fef1026494d4c26c12951c077c")
        self.assertEqual(review(HERE / "rc2")["stops"], dict(persistent=[], snapshot=[
            "n4b.leaf_repair", "n4b.image_error", "n4b.image_repair"]))

    def reject(self, change, expected):
        case = json.loads(self.raw)
        change(case)
        with self.assertRaisesRegex(ValueError, expected):
            check(case, "r6c", 0)

    def test_cannot_drop_final_repair_or_change_its_result(self):
        self.reject(lambda c: c["samples"].pop(), "schedule")
        self.reject(lambda c: c["runs"]["P"].update(trace=""), "diagnostics")
        self.reject(lambda c: c["runs"]["A"]["memory"].update(trace=""), "diagnostics")

    def test_cannot_replace_bad_outcomes_or_swap_compilers(self):
        self.reject(lambda c: c["runs"]["P"]["events"][-1].__setitem__(1, 0), "lifetime")
        self.reject(lambda c: c["runs"]["S"]["memory"]["rss_exit"][3].__setitem__(1, 0), "exit")
        self.reject(lambda c: c["runs"]["R"].update(mode="snapshot"), "mode")

    def test_reject_changed_rom_and_missing_memory(self):
        self.reject(lambda c: c["inputs"].pop("code.hex"), "inputs")
        self.reject(lambda c: c["runs"]["P"]["memory"]["rss_exit"][0].__setitem__(0, 0), "RSS")
