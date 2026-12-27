"""Ensure annotations and storage cannot silently change total hardware cost."""

from copy import deepcopy
import unittest

from .report import costs, review


class Costs(unittest.TestCase):
    def setUp(self):
        kinds = {"$_DFF_P_": 2, "$_OR_": 3, "$scopeinfo": 4}
        self.record = dict(mapped=dict(flops=2, cells=5),
                           logic=dict(kinds=kinds, metadata=4, combinational=3, depth=2))

    def test_scope_is_not_hardware(self):
        costs(self.record)
        for group, field, value in (("mapped", "cells", 9), ("mapped", "flops", 1),
                                    ("logic", "depth", 4), ("logic", "metadata", 3)):
            record = deepcopy(self.record)
            record[group][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                costs(record)

    def test_latch(self):
        kinds = self.record["logic"]["kinds"]
        kinds["$_DLATCH_P_"] = kinds.pop("$_OR_")
        with self.assertRaisesRegex(ValueError, "unexpected"):
            costs(self.record)

    def test_incomplete(self):
        with self.assertRaisesRegex(ValueError, "both buses"):
            review(dict(projects={"axi/poll": {}}))
