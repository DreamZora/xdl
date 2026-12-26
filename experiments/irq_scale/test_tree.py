"""Independent checkpoints for the aggregate IRQ workload."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import generate, model


class Tree(unittest.TestCase):
    def test_first_and_last_source_compete(self):
        for banks in (1, 2, 31, 32):
            rows, details = model.suite(banks)
            self.assertEqual(details["claims"], 3)
            self.assertEqual(rows[1][1]["irq"], 0)
            self.assertEqual(rows[2][1]["winner"], 32*banks-1)
            self.assertEqual(rows[3][2]["winner"], 32*banks-1)
            self.assertEqual(rows[3][1]["winner"], 0)
            self.assertEqual(rows[4][1]["pending"], 1)
            self.assertEqual(rows[5][1]["pending"], 0)
            self.assertEqual(rows[6][1]["enabled"], model.MASK if banks == 32 else 0)
            self.assertEqual(rows[-1][2]["accepted"], 1)
            self.assertFalse(any(rows[-1][1].values()))

    def test_source_identity_and_claim_order(self):
        rows, details = model.suite(32, quick=False)
        self.assertEqual(details["distinct_winners"], 1024)
        tags = [0]*1024
        for bit in range(10):
            for group in range(32):
                pins, after, _ = rows[9 + 33*bit + group]
                self.assertEqual(pins["bank"], group)
                for lane in range(32):
                    if after["pending"] & (1 << lane):
                        tags[32*group+lane] |= 1 << bit
        self.assertEqual(tags, list(range(1024)))
        claims = [before["winner"] for p, _, before in rows if not p["rst"] and before["accepted"]]
        self.assertEqual(claims, [1023, 0, 0, *range(1024)])
        self.assertTrue(all(not any(x[k] for k in ("irq", "pending")) for _, x, _ in rows[-33:]))

    def test_reject_sizes_before_output(self):
        for count in (0, 33, True, 0.5):
            with TemporaryDirectory() as tmp:
                p = Path(tmp)
                with self.assertRaises(ValueError):
                    generate.materialize(p, count)
                with self.assertRaises(ValueError):
                    model.suite(count)
                self.assertEqual(list(p.iterdir()), [])

    def test_only_topology_changes(self):
        snapshots = []
        for count in (30, 31, 32, 30):
            with TemporaryDirectory() as tmp:
                p = Path(tmp)
                top = generate.materialize(p, count)
                manifest = json.loads((p / "project.json").read_text())
                self.assertEqual(manifest["top"], top)
                self.assertEqual(manifest["banks"], count)
                self.assertEqual(manifest["libraries"], ["IrqBank", "IrqCell"])
                snapshots.append(manifest["sources"])
        self.assertEqual(snapshots[0], snapshots[-1])
        changes = {k for k in snapshots[0] if len({s[k] for s in snapshots}) > 1}
        self.assertEqual(changes, {"IrqTree.xdl"})
