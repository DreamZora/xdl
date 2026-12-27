"""Verify the archived balanced run and the recorded, unbalanced pilot."""

from copy import deepcopy
from itertools import combinations
import json
from pathlib import Path
import unittest

from .__main__ import MODES, ORDERS, totals, verify


class Measurements(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(Path(__file__).with_name("results.json").read_bytes())

    def test_all_pair_orders_and_positions(self):
        for a, b in combinations(MODES, 2):
            self.assertEqual(sum(o.index(a) < o.index(b) for o in ORDERS), 2)
        for column in zip(*ORDERS):
            self.assertEqual(set(column), set(MODES))

    def test_archive(self):
        verify(self.report)
        self.assertEqual(self.report["rounds"], 20)
        self.assertEqual(self.report["compiler"],
                         "5315edc05682046c7e0fa53432965024610356db9756113dd5bdf9e88c9e3bdb")
        expected = dict(hits=19, rebuilt=17, trial_hits=22, trial_rebuilt=14)
        self.assertEqual({k: self.report["totals"][k] for k in expected}, expected)
        pilot = json.loads(Path(__file__).with_name("rotation.json").read_bytes())
        self.assertEqual(pilot["totals"], totals(pilot["steps"], pilot["rounds"]))
        self.assertEqual(pilot["compiler"], self.report["compiler"])
        for k, row in pilot["steps"].items():
            for field in row.keys() - {"samples", "stats"}:
                self.assertEqual(row[field], self.report["steps"][k][field])

    def test_invalid_archive(self):
        for step, key, bad in (("private", "trial_hits", ["low"]), ("unused", "trial_rebuilt", ["high"]),
                               ("unused", "lock_sha256", self.report["steps"]["initial"]["lock_sha256"]),
                               ("alternate", "samples", []), ("wrong_vectors", "code", "E_LOCK")):
            with self.subTest(step=step, key=key):
                report = deepcopy(self.report)
                report["steps"][step][key] = bad
                with self.assertRaises(ValueError):
                    verify(report)
