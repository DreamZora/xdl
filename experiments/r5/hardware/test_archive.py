"""Replay the archived independent references without an HDL installation."""
import json
import unittest

from .report import ARCHIVE, review


class Archive(unittest.TestCase):
    def test_matrix(self):
        report = json.loads(ARCHIVE.read_text())
        self.assertEqual(review(report), dict(exports=24, replays=48, firmware_cycles=74264,
                                              scan_cycles=12288,
                                              samples=dict(axi=3463, ahb=3071, fast=2749)))
        for profile, commits in (("poll", 160), ("irq", 166)):
            for bus in ("axi", "ahb", "fast"):
                run = report["inputs"][f"{bus}/{profile}"]
                self.assertEqual(run["retired"], commits + (4 if bus == "fast" else 0))
                self.assertEqual(run["pending"], [2, 2, 3, 0] if bus == "fast" else [2, 3, 0])
