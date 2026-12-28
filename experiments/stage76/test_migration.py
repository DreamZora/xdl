"""Offline negative controls for the migration matrix. Full verification uses real kits."""
from copy import deepcopy
import unittest

from . import PHASES, WIDTHS, samples
from .__main__ import compare
from .recovery import positions


class Contract(unittest.TestCase):
    def test_backpressure_exchange_and_reset(self):
        for width in WIDTHS:
            rows = list(samples(width))
            self.assertEqual(len(rows), 12)
            first = rows[1]["inputs"]["data"]
            self.assertNotEqual(first, rows[2]["inputs"]["data"])
            for stalled, later in zip(rows, rows[1:]):
                if (stalled["inputs"]["valid"] and not stalled["inputs"]["rst"]
                        and not stalled["before"]["ready"]):
                    self.assertTrue(later["inputs"]["valid"])
                    self.assertEqual(later["inputs"]["data"], stalled["inputs"]["data"])
            self.assertTrue(all(0 <= r["inputs"]["data"] < 1 << width for r in rows))
            self.assertEqual([r["expect"]["payload"] for r in rows[1:4]], [first] * 3)
            self.assertEqual(rows[4]["before"]["payload"], first)
            self.assertEqual(rows[4]["expect"]["payload"], rows[4]["inputs"]["data"])
            self.assertEqual(rows[5]["expect"]["full"], 0)
            self.assertEqual(rows[5]["expect"]["payload"], rows[4]["inputs"]["data"])
            self.assertEqual(rows[8]["before"]["full"], 1)
            self.assertEqual(rows[8]["expect"], dict(payload=0, full=0, ready=1, tag=10))

    def test_physical_pins_are_not_original_pins(self):
        views = ("v", "sv")
        rtl = dict.fromkeys(views, "data\n")
        bound = dict.fromkeys(views, "wire\ndata\n")
        logical = dict.fromkeys(views, dict(line=1, column=1, end_column=5, name="data"))
        physical = dict.fromkeys(views, dict(line=2, column=1, end_column=5, name="data"))
        sites = {i: dict(connections={"data": logical}, bound_connections={"data": physical}) for i in range(12)}
        self.assertEqual(positions(deepcopy(sites), rtl, bound, True)["positions"], 24)
        bad = deepcopy(sites)
        del bad[0]["bound_connections"]
        with self.assertRaisesRegex(ValueError, "wrong binding view"):
            positions(bad, rtl, bound, True)
        sites[0]["bound_connections"] = {"data": logical}
        with self.assertRaisesRegex(ValueError, "wrong bound pin"):
            positions(sites, rtl, bound, True)


class Matrix(unittest.TestCase):
    def setUp(self):
        self.kits = dict(old=dict(compiler="0", version="xdl 0.6.0"),
                         new=dict(compiler="1", version="xdl 1.0.0-rc.1"))
        first = dict(compiler="0", bundle="old", added=None, cache="rebuilt", behavior="trace", previous="none")
        fresh = dict(first, compiler="1", bundle="new", added={"positions": 24})
        self.records = dict(baseline=first, fresh=fresh, upgrade=dict(fresh, previous="E_BUNDLE"),
                            rollback=dict(first, cache="reused", previous="E_BUNDLE"))

    def test_one_change_at_a_time(self):
        self.assertEqual(compare(self.records, self.kits), dict(behavior="trace"))
        for name, change in (("upgrade", dict(cache="reused")), ("rollback", dict(behavior="different")),
                             ("upgrade", dict(added=None)), ("rollback", dict(compiler="1")),
                             ("upgrade", dict(previous="none")), ("fresh", dict(bundle="other"))):
            with self.subTest(name=name, change=change), self.assertRaises(ValueError):
                mutated = deepcopy(self.records)
                mutated[name].update(change)
                compare(mutated, self.kits)

    def test_missing_evidence(self):
        for name in PHASES:
            with self.assertRaisesRegex(ValueError, "incomplete migration"):
                compare({k: v for k, v in self.records.items() if k != name}, self.kits)
            with self.assertRaisesRegex(ValueError, "incomplete measurements"):
                mutated = deepcopy(self.records)
                del mutated[name]["behavior"]
                compare(mutated, self.kits)
