import copy
import gzip
import json
import unittest

from ..stage86reuse.__main__ import verify as paired
from ..stage86session import HERE as PRIOR
from ..stage86session.check import verify as hardware
from . import HERE, PATCH
from .report import decision
from .work import verify


def load(part):
    return json.loads(gzip.decompress((HERE / part).read_bytes()))


class FirstError(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = paired(HERE / "results", patch=PATCH)

    def test_unchanged_work_and_correct_identity(self):
        checks = load("checks.json.gz")
        self.assertEqual(sum(map(len, hardware(checks, patch=PATCH).values())), 15)
        checks["regular"] = json.loads(gzip.decompress((PRIOR / "checks.json.gz").read_bytes()))["regular"]
        with self.assertRaisesRegex(ValueError, "changed lock"):
            hardware(checks, patch=PATCH)

    def test_old_trial_has_a_distinct_failure(self):
        old = json.loads((PRIOR / "results/summary.json").read_bytes())
        self.assertTrue(old["passed"])
        self.assertFalse(decision(old)["n4b_within_noise"])
        observed = decision(self.results)
        self.assertTrue(observed["edit_pass"])
        self.assertTrue(observed["n4b_within_noise"])

    def test_any_error_metric_can_block_acceptance(self):
        for i in (0, 1):
            for field in ("cpu", "wall"):
                changed = copy.deepcopy(self.results)
                metric = changed["windows"][i]["systems"]["n4b"]["steps"]["error"][field]
                metric["ratio"] = metric["noise"] + 0.00001
                self.assertFalse(decision(changed)["n4b_within_noise"])

    def test_all_four_combinations(self):
        data = load("work.json.gz")
        self.assertEqual(verify(data), 184)
        data["index"]["rows"]["n4b"]["again_error"]["markers"].pop()
        with self.assertRaisesRegex(ValueError, "transfer"):
            verify(data)

    def test_reindex_or_reordered_insert_is_visible(self):
        for step in ("error", "leaf"):
            data = load("work.json.gz")
            markers = data["86f"]["rows"]["r6c"][step]["markers"]
            if step == "error":
                markers[0] = "?index"
            else:
                markers.append("+unexpected")
            with self.assertRaisesRegex(ValueError, "index|summary"):
                verify(data)
