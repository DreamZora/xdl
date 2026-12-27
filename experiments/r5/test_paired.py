"""Recreate the six system traces and cross-check their independent archives."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage8b import system as original
from . import native, paired, system

HERE = Path(__file__).parent
BUSES = {"axi": "axi", "registered": "ahb", "direct": "fast"}


class Archive(unittest.TestCase):
    def test_reference_and_deliverables(self):
        data = json.loads(paired.RESULTS.read_text())
        hardware = json.loads((HERE/"hardware/results.json").read_text())
        edits = json.loads((HERE/"edits/results.json").read_text())
        self.assertTrue(data["rebuilt"])
        self.assertEqual(data["engine"], "interpreter")
        self.assertEqual(data["tools"]["xdl_sha256"], hardware["tools"]["compiler_sha256"])
        self.assertEqual(data["tools"]["xdl_sha256"], edits["tools"]["xdl_sha256"])
        self.assertEqual(set(data["projects"]), set(paired.PROFILES))
        for profile, group in data["projects"].items():
            reference = json.loads(json.dumps(paired.run(profile)))
            self.assertEqual(group.keys(), BUSES.keys())
            for mode, result in group.items():
                with self.subTest(profile=profile, mode=mode):
                    actual = result.copy()
                    self.assertIn("E_TARGET: LLVM ORC does not support memory", actual.pop("orc_rejection"))
                    binding = actual.pop("bindings")
                    self.assertEqual(actual, reference[mode])
                    self.assertEqual(binding["sta"], "not_run")
                    self.assertEqual(binding["memory_bits"], 16384)
                    self.assertEqual(binding["clock_bindings"], 27 if mode == "axi" else 24)
                    bus = BUSES[mode]
                    name = f"{bus}/{profile}"
                    inputs = hardware["inputs"][name]
                    self.assertEqual(inputs["vectors_sha256"], result["vectors_sha256"])
                    self.assertEqual(inputs["retired"], result["events"]["counts"]["commit"])
                    self.assertEqual(inputs["final_sha256"], result["events"]["ram_sha256"])
                    if mode == "direct":
                        continue
                    restored = edits["projects"][f"{bus}-{profile}"]
                    self.assertEqual(restored["events_sha256"], result["events"]["ordered_sha256"])
                    for key in ("vectors_sha256", "manifest_sha256"):
                        self.assertEqual(restored[key], result[key])
                    self.assertEqual(restored["images"], binding["images"])
                    for target in ("sv", "v"):
                        self.assertEqual(hardware["projects"][name][target]["sha256"],
                                         restored["outputs"][target])


class Corruption(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as tmp:
            cls.case = system.prepare(Path(tmp), "irq", fast=True)
            cls.actual = system.audit(cls.case, cls.case.rows)[0]
        with TemporaryDirectory() as tmp:
            case = original.prepare(Path(tmp), "r6a2", "irq")
            cls.expected = native(case.rows, case.samples)

    def test_scan_checks_effects_not_just_contents(self):
        for index, signal in ((0, "hready"), (self.case.samples, "s1_awvalid"),
                              (-1, "psel"), (-1, "hresp"), (-1, "probe_ram")):
            with self.subTest(index=index, signal=signal):
                rows = self.case.rows.copy()
                pins, post, pre = rows[index]
                rows[index] = pins, post | {signal: post[signal] ^ 1}, pre
                with self.assertRaisesRegex(ValueError, signal):
                    system.audit(self.case, rows)

    def test_only_the_recorded_divergence_is_accepted(self):
        with self.assertRaisesRegex(ValueError, "event 78:"):
            paired.relation(self.expected, self.actual, False)
        for index in (1, 77, 81, -1):
            with self.subTest(index=index):
                events = list(self.actual.events)
                events[index] = replace(events[index], kind="damaged")
                with self.assertRaises(ValueError):
                    paired.relation(self.expected, replace(self.actual, events=tuple(events)), True)
        with self.assertRaisesRegex(ValueError, "terminal effects"):
            paired.relation(self.expected, replace(self.actual, tx=()), True)
