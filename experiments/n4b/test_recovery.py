"""Recovery samples keep earlier writes but never consume a cancelled transfer."""
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import unittest

from ..n4a import layout
from . import firmware, recovery


class RecoveryTest(unittest.TestCase):
    def test_reconstruct_snapshots(self):
        archive = json.loads(Path(__file__).with_name("recovery.json").read_bytes())
        original = json.loads(Path(__file__).with_name("results.json").read_bytes())
        self.assertEqual(archive["manifest_sha256"], original["projects"]["irq_retry"]["manifest_sha256"])
        initial = layout.initial()
        goal = layout.expected()
        work = firmware.WORK
        before = int.from_bytes(initial[work:work+4], "little")
        index = 2
        for name, increments, writes in zip(recovery.STAGES, (0, 9, 47, 85, 85),
                                             (0, 0, 2, 4, 442), strict=True):
            stage = archive["stages"][name]
            self.assertEqual((stage["begin"], stage["physical_dma_writes"]), (index, writes))
            done = name == "finish"
            snapshot = bytearray(goal if done else initial)
            if not done:
                snapshot[512:512+4*writes] = goal[512:512+4*writes]
            snapshot[work:work+4] = (before+increments).to_bytes(4, "little")
            self.assertEqual(stage["memory_sha256"], sha256(snapshot).hexdigest())
            self.assertEqual(stage["interrupts"], 3 if done else 0)
            self.assertEqual(stage["completed"], 2 if done else 0)
            index = stage["edge"]+recovery.SCAN+1
        self.assertEqual(archive["samples"], index-1)
        self.assertEqual(archive["phases"], 2*index-3)
        self.assertEqual(archive["scans"], 5*recovery.SCAN)

    def test_reset_cancels_r_and_scan_is_checked(self):
        rows = list(islice(recovery.reference(), 156+recovery.SCAN))
        self.assertEqual(rows[155][0]["rst"], 1)
        self.assertEqual(rows[155][2]["d_rvalid"] & rows[155][2]["d_rready"], 1)
        self.assertEqual(rows[155][1], rows[0][1])
        with self.assertRaisesRegex(ValueError, "missing compute checkpoint"):
            recovery.audit(rows)
        rows[-1][1]["probe_ram"] ^= 1
        with self.assertRaisesRegex(ValueError, "sample 1180: probe_ram differs at 0xffc"):
            recovery.audit(rows)
        rows[155][1]["busy"] = 1
        with self.assertRaisesRegex(ValueError, "sample 156: wrong read cancellation"):
            recovery.audit(rows)
