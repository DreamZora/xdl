"""Counterexamples for provenance, missing responses and lifetime checks."""
import json
import unittest

from ..stage90reuse import digest
from . import HERE, ROUNDS
from .review import check, review

ARCHIVE = HERE / "rc2"


def raw(name="objects"):
    return json.loads((ARCHIVE / f"{name}.json").read_bytes())


class Memory(unittest.TestCase):
    def test_complete(self):
        expected = json.loads((ARCHIVE / "digests.json").read_text())
        self.assertEqual(expected, {mode: digest(ARCHIVE / f"{mode}.json") for mode in ROUNDS})
        result = review(ARCHIVE)
        low, high = result["plain"]["server"]["last_half_range"]
        self.assertLess(high - low, 64)
        self.assertTrue(any(b < a for a, b in zip(result["objects"]["visits"],
                                                   result["objects"]["visits"][1:])))
        self.assertEqual(set(result["flat"]["visits"]), {0})
        self.assertGreater(result["trace"]["current"][3], result["trace"]["current"][5])

    def test_old_document_or_snapshot(self):
        for name in ("old", "remaining"):
            row = raw()
            row["log"][3][name] += 1
            with self.assertRaisesRegex(ValueError, "retained"):
                check(row, "objects")

    def test_process_replaced(self):
        row = raw("plain")
        row["samples"][7]["compiler"]["pid"] += 1
        with self.assertRaisesRegex(ValueError, "resident process"):
            check(row, "plain")

    def test_short_task_or_missing_execution(self):
        row = raw()
        row["samples"].pop()
        with self.assertRaisesRegex(ValueError, "missing memory"):
            check(row, "objects")
        row = raw()
        row["executions"] = row["diagnostics"]
        with self.assertRaisesRegex(ValueError, "behavior"):
            check(row, "objects")

    def test_missing_units_or_unpatched_copy(self):
        row = raw()
        row["log"][-1]["calls"]["units"] -= 1
        with self.assertRaisesRegex(ValueError, "incomplete"):
            check(row, "objects")
        row = raw("flat")
        row["log"][3]["visits"] = 1
        with self.assertRaisesRegex(ValueError, "closure"):
            check(row, "flat")

    def test_wrong_traced_bytes(self):
        row = raw("trace")
        row["log"][-2]["peak"] = 1
        with self.assertRaisesRegex(ValueError, "allocation snapshot"):
            check(row, "trace")
