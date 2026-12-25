import unittest
from dataclasses import replace

from .contract import Divergence, compare, expected, inject


class ContractTests(unittest.TestCase):
    def test_controls(self):
        rows = expected()
        self.assertEqual(len(rows), 22)
        self.assertEqual(inject(rows, rows),
                         {"writeback": 3, "duplicate": 4, "missing": 18})

    def test_extra_or_missing_tail(self):
        rows = expected()
        for length in (21, 23):
            with self.assertRaises(Divergence) as failed:
                compare(rows, (rows + rows)[:length])
            self.assertEqual(failed.exception.index, min(22, length))

    def test_actual_difference_precedes_injection(self):
        rows = expected()
        bad = rows.copy()
        bad[5] = replace(rows[5], next_pc=0)
        with self.assertRaises(Divergence) as failed:
            inject(rows, bad)
        self.assertEqual(failed.exception.index, 5)
