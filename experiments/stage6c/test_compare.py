"""Check pairing independently of tool availability and execution time."""
import unittest

from .compare import paired


def pairs(a, b):
    runs = {label: (dict(job=key) for key in keys)
            for label, keys in (("baseline", a), ("candidate", b))}
    return list(paired(runs, 10, ("job",)))


class Pairs(unittest.TestCase):
    def test_reproducible_order_and_adjacent_jobs(self):
        rows = pairs(range(10), range(10))
        self.assertEqual(rows, pairs(range(10), range(10)))
        self.assertEqual({r["revision"] for r in rows[::2]}, {"baseline", "candidate"})
        for i, (a, b) in enumerate(zip(rows[::2], rows[1::2], strict=True)):
            self.assertEqual((a["job"], b["job"]), (i, i))
            self.assertEqual((a["revision_position"], b["revision_position"]), (1, 2))
            self.assertNotEqual(a["revision"], b["revision"])

    def test_mismatched_missing_and_extra_jobs(self):
        for different in (range(1, 11), range(9), range(11)):
            with self.subTest(different=different), self.assertRaises(ValueError):
                pairs(range(10), different)
