"""Offline invariants on actual delivery runs and the original failure."""

from collections import Counter
from hashlib import sha256
import json
import unittest

from . import HERE, ORIGINAL, RC, REVERSED, inputs
from .output import CASES


class Delivery(unittest.TestCase):
    def setUp(self):
        self.record = json.loads((HERE/"results.json").read_bytes())

    def test_identity_and_inputs(self):
        self.assertEqual(self.record["rc1"], RC)
        self.assertNotEqual(self.record["compiler"], RC)
        self.assertEqual(self.record["inputs"],
                         {key: sha256(text.encode()).hexdigest() for key, text in inputs().items()})

    def test_original_failure_and_controls(self):
        records = self.record["outputs"]
        self.assertEqual(set(records), {"rc1", "fixed"})
        labels = {r[0] for r in CASES}
        for rows in records.values():
            self.assertEqual(set(rows), labels)
        expected = {r[0] for r in CASES if r[3] == "prefix"}
        self.assertEqual(len(expected), 5)
        self.assertEqual(self.record["changed"], sorted(expected))
        for key, _, _, kind in CASES:
            before, after = records["rc1"][key], records["fixed"][key]
            if key in expected:
                self.assertEqual([r["status"] for r in before], [0, 1])
                self.assertTrue(before[0]["changed"])
                self.assertIn("Not a directory", before[1]["error"])
                self.assertIn("block", after[0]["error"])
            else:
                self.assertEqual(before, after)
            allowed = kind in {"pinned", "unrelated"}
            self.assertEqual([r["status"] for r in after], [int(not allowed)]*2)
            self.assertEqual([r["changed"] for r in after], [allowed]*2)

    def test_warm_cold_scope(self):
        sessions = self.record["shared"]["sessions"]
        self.assertEqual(len(sessions), 48)
        self.assertEqual(Counter(x.get("error", "ok") for x in sessions.values()),
                         dict(ok=24, E_LOCK=9, E_REQUEST=2, E_CHANGED=1, E_IO=2,
                              E_EXTENSION=3, E_LIBRARY=3, E_IMPORT=4))
        self.assertFalse(sessions["first"]["plan_reused"])
        self.assertTrue(sessions["warm"]["plan_reused"])
        for name in ("same_mtime", "overlay", "root_b", "virtual"):
            self.assertEqual(sessions[name]["y"], REVERSED)
        for name in ("first", "warm", "same_text", "source_back", "final"):
            self.assertEqual(sessions[name]["y"], ORIGINAL)
        self.assertEqual(sessions["transitive"], sessions["demoted"])
        self.assertEqual(sessions["ambiguous_0"]["location"]["line"], 1)

    def test_logical_trace_cannot_validate_physical_pins(self):
        rows = self.record["shared"]["hardware"]
        self.assertEqual(rows["normal"]["lock"], rows["alternate"]["lock"])
        self.assertNotEqual(rows["normal"]["lock"], rows["crossed"]["lock"])
        self.assertEqual(rows["normal"]["xdl"], rows["crossed"]["xdl"])
        for dialect in ("v", "sv"):
            self.assertEqual(rows["normal"][dialect]["physical"], ORIGINAL)
            self.assertEqual(rows["alternate"][dialect]["physical"], REVERSED)
            self.assertEqual(rows["crossed"][dialect]["physical"], REVERSED)
            self.assertEqual(rows["crossed"][dialect]["wrong"], [2, 3])
