"""Fast archive checks. The separate --check regenerates every reference trace."""
import json
import unittest

from ..generate import graph
from . import NAMES, TARGETS
from .report import ARCHIVE, check_record, differences, review


class CompleteHardware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(ARCHIVE.read_bytes())

    def test_all_hardware_and_deltas(self):
        projects = self.report["projects"]
        self.assertEqual(set(projects), set(NAMES))
        self.assertEqual(self.report["delta"], differences(projects))
        for name, results in projects.items():
            core, profile = name.split("/")
            self.assertEqual(set(results), set(TARGETS))
            for target, record in results.items():
                check_record(graph(core), profile, target, record)

    def test_scanned_contents_and_bit_coverage(self):
        cases = self.report["inputs"]
        self.assertEqual(set(cases), set(NAMES))
        for name, record in cases.items():
            self.assertEqual(record["outputs"], 147)
            self.assertEqual(record["output_bits"], 1489)
            self.assertEqual(record["scan"], 256)
            self.assertEqual(record["cpu"]["scratch"], record["scratch"])
            self.assertEqual(bool(record["collisions"]), name.endswith("/race"))
        for profile in ("quiet", "race", "retry"):
            a, b = (cases[f"{core}/{profile}"] for core in ("old", "pipe"))
            self.assertEqual(a["rom_sha256"], b["rom_sha256"])
            self.assertEqual(a["ram_sha256"] != b["ram_sha256"], profile == "race")
            self.assertNotEqual(a["vectors_sha256"], b["vectors_sha256"])

    def test_interpreter_and_hardware_observe_the_same_program(self):
        software = json.loads((ARCHIVE.parents[1] / "results.json").read_bytes())
        self.assertEqual(software["tools"]["xdl_sha256"], self.report["tools"]["compiler_sha256"])
        for name, hardware in self.report["inputs"].items():
            original = software["projects"][name]
            for field in ("vectors_sha256", "samples", "scan", "cpu"):
                self.assertEqual(original[field], hardware[field])
            for field in ("scratch", "collisions", "commands"):
                self.assertEqual(original["memory"][field], hardware[field])
            self.assertEqual(original["firmware_sha256"], hardware["rom_sha256"])
            self.assertEqual(original["memory"]["memory_sha256"], hardware["ram_sha256"])

    def test_missing_profile_rejected_before_replay(self):
        with self.assertRaisesRegex(ValueError, "all three profiles"):
            review(self.report | {"inputs": {}})
