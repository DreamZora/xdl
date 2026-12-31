"""Relate archived build results to the same oracle, dependency lock and hardware."""
from hashlib import sha256
import unittest

from xumi_tools.project import digest, encoded
from ..stage30c.measure import load
from . import EXAMPLE, HERE, rows
from .__main__ import verify
from .edits import ALL, LEFT
from .faults import SOURCES


class TestPair(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = load(HERE/"results.json")
        cls.cases = cls.report["cases"]

    def test_streams(self):
        device = load(HERE/"hardware.json")
        self.assertEqual(self.report["versions"]["interpreter"], device["compiler"])
        self.assertEqual(self.report["example"], digest(EXAMPLE/"xumi.lock"))
        verify(self.cases, device["cases"])
        for mode, case in self.cases.items():
            expected = [dict(sample=n, after=r["expect"], before=r.get("before"))
                        for n, r in enumerate(rows(mode), 1)]
            for engine in ("interpreter", "orc"):
                trailer = dict(status="ok", samples=649, checked=649, engine=engine)
                self.assertEqual(case["logs"][engine], sha256(encoded(expected+[trailer])).hexdigest())

    def test_scope(self):
        for mode, case in self.cases.items():
            edits = case["edits"]
            for name in ("hit", "undo_alias", "undo_leaf"):
                self.assertEqual(edits[name], edits["prime"] | {"rebuilt": []})
            self.assertEqual(edits["alias"]["rebuilt"], LEFT)
            self.assertEqual(edits["edit_leaf"]["rebuilt"], ALL)
            self.assertEqual(edits["edit_leaf"]["changed_lines"], 6 if mode == "inline" else 1)
            self.assertEqual(edits["stale_alias"]["code"], "E_LOCK")
            self.assertEqual(edits["stale_leaf"]["code"], "E_LOCK")
            graph = case["graph"]
            expected = {"inline": (4, 5), "std": (6, 11)}.get(mode, (11, 25))
            self.assertEqual((graph["definitions"], graph["sites"]), expected)
            self.assertEqual(list(graph["state"].values()), [18, 18])
            self.assertEqual(graph["state_reject"]["source"], "std/XDelay.xum")
            self.assertEqual(len(graph["pure"]), 0 if mode == "inline" else 2)
        edits = self.cases["user"]["edits"]
        self.assertEqual(edits["tamper"]["code"], "E_LOCK")
        self.assertEqual(edits["split"]["code"], "E_LIBRARY")
        self.assertEqual(edits["wrong_reference"]["code"], "E_MISMATCH")
        self.assertEqual(edits["return"], edits["prime"] | {"rebuilt": []})

    def test_rejections(self):
        errors = self.report["faults"]
        for name, (code, body) in SOURCES.items():
            row = errors[name]
            self.assertEqual(row["code"], code)
            self.assertIn(row["line"], range(1, len(body.splitlines())+1))
            self.assertIn(row["column"], range(1, len(body.splitlines()[row["line"]-1])+1))
        self.assertEqual(errors["cross"]["reason"], "multiple domains")
        self.assertEqual(errors["interpreter"], errors["orc"])
        self.assertIn("sample 3 phase=after signal=ready", errors["orc"])
