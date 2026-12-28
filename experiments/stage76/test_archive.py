"""Verify the paired static release summary without requiring installed kits."""
import json
import unittest

from . import HERE, PHASES, WIDTHS, fingerprint
from .__main__ import compare
from .audit import FAILURES
from .protocol import EMITS, row_trace


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary = json.loads((HERE / "results.json").read_bytes())
        cls.data = cls.summary["observations"]

    def test_releases(self):
        self.assertFalse(self.summary["preflight"])
        kits = self.summary["kits"]
        old, new = kits["old"], kits["new"]
        self.assertEqual(old["compiler"], "5011bb6bf4b8302698572d7b216deaf83d9b51e46974fb496756e112115ea616")
        self.assertEqual(new["compiler"], "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a")
        self.assertEqual((old["version"], new["version"]), ("xdl 0.6.0", "xdl 1.0.0-rc.1"))
        self.assertEqual(old["stdlib"], new["stdlib"])
        phases = self.summary["phases"]
        records = {k: v | self.data for k, v in phases.items()}
        self.assertEqual(compare(records, kits), self.data)
        self.assertEqual([phases[k]["added"]["positions"] for k in PHASES], [0, 24, 24, 0])
        self.assertNotEqual(phases["baseline"]["bundle"], phases["upgrade"]["bundle"])

    def test_contract(self):
        self.assertEqual(len(self.data["catalog"]), 45)
        self.assertIn("std.flow.XStored", self.data["catalog"])
        self.assertEqual(set(self.data["language"]["outputs"]), set(EMITS))
        self.assertEqual(self.data["language"]["parameter"], "E_PARAM")
        behavior = self.data["behavior"]
        traces = {w: row_trace(w) + [dict(status="ok", engine="interpreter", samples=12, checked=12)]
                  for w in WIDTHS}
        self.assertEqual(behavior["implicit"], fingerprint(traces))
        self.assertEqual((behavior["widths"], behavior["samples"], behavior["events"]), (16, 192, 48))
        failure = self.data["diagnostic"]
        self.assertEqual(failure["code"], "E_MISMATCH")
        self.assertEqual((failure["primary"]["file"], failure["primary"]["line"]), ("Slot.xdl", 16))
        self.assertEqual([failure["event"][k] for k in ("index", "phase", "signal", "expected", "actual")],
                         [3, "after", "payload", 226, 227])

    def test_refusals_and_recovery(self):
        self.assertEqual(self.data["failures"], {"code.hex": "E_LOCK", "lib/user/Lookup.xdl": "E_LOCK",
                                                "stdlib/trial/XStored.xdl": "E_LOCK",
                                                "stdlib/user/lookup.xdl": "E_LIBRARY"})
        self.assertEqual(self.data["binding"]["stale"], "E_LOCK")
        self.assertTrue(self.data["readonly"]["retained"])
        tools = self.data["tools"]
        self.assertEqual({k: v["status"] for k, v in tools.items()}, FAILURES)
        self.assertEqual({k: v["replay"] for k, v in tools.items()}, FAILURES)
        self.assertEqual({v["recovered"] for v in tools.values()}, {"ok"})
        self.assertEqual(len({v["report"] for v in tools.values()}), 1)
