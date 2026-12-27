"""Cross-check all hardware workloads with the independently replayed native MCU."""
import json
import unittest

from .report import ARCHIVE, review


class Archive(unittest.TestCase):
    def test_six_pairs(self):
        report = json.loads(ARCHIVE.read_text())
        live = json.loads((ARCHIVE.parent.parent / "results.json").read_text())["projects"]
        self.assertEqual(review(report), dict(exports=24, replays=48, firmware_cycles=57872,
                                              scan_cycles=12288,
                                              samples=dict(axi=2821, ahb=2390, fast=2023)))
        for name, inputs in report["inputs"].items():
            bus, profile = name.split("/")
            run = live[profile][bus]
            after = inputs["after"]
            with self.subTest(name=name):
                self.assertTrue(inputs["same_events"])
                self.assertEqual(inputs["before"]["samples"], run["r5_samples"])
                self.assertEqual(after["samples"], run["samples"])
                self.assertEqual(inputs["events"], run["effective"])
                self.assertEqual(inputs["vectors_sha256"], run["vectors_sha256"])
                self.assertEqual(after["overlap"], run["checks"]["overlap"])
                self.assertEqual(after["discarded"], len(run["checks"]["discarded"]))
                self.assertEqual(after["physical"], after["retired"] + after["discarded"])
                for target, result in report["projects"][name].items():
                    cpu = result["logic"]["cpu"]
                    self.assertEqual(cpu["offered_pc"], 32)
                    self.assertEqual(cpu["phase"], 7 if target in ("sv", "v") else 3)
