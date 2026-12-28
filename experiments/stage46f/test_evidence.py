"""Validate the saved inventory offline, including non-exported source content."""
from copy import deepcopy
import json
import unittest

from .evidence import HERE, verify


class Inventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved = json.loads((HERE/"results.json").read_bytes())

    def test_sources_and_signatures(self):
        verify(self.saved, rc1=True)
        self.assertEqual(len(self.saved["files"]), 63)
        self.assertEqual(len(self.saved["signatures"]), 45)
        self.assertEqual(sum(row.get("summary", {}).get("checked", 0)
                             for row in self.saved["callers"].values()), 89)

    def test_incomplete_or_stale_inputs_never_pass(self):
        for fault in ("private", "source", "signature", "visible", "missing", "caller"):
            report = deepcopy(self.saved)
            if fault == "private":
                del report["files"]["stdlib/std/XPad64.xdl"]
            if fault == "source":
                report["files"]["stdlib/std/queues.xdl"]["sha256"] = "1"*64
            if fault == "signature":
                sig = report["signatures"]["std.coding.XPopCount"]["interface"]
                sig["inputs"]["data_in"]["width"] += 1
            if fault == "visible":
                report["files"]["stdlib/std/XCount8.xdl"]["public"] = True
            if fault == "missing":
                del report["signatures"]["std.arb.XRoundRobin"]
            if fault == "caller":
                report["callers"]["examples/std/MaskedPick"]["summary"]["checked"] -= 1
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                verify(report, rc1=True)
