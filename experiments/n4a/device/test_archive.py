"""Ensure the archived device replay still matches today's CPU-free test vectors."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage7d.measure import digest
from . import stage_sources
from .audit import check
from .host import FIRST, VECTORS, schedule


class TestArchive(unittest.TestCase):
    def test_evidence(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        host = schedule()
        self.assertEqual(report["samples"], len(host.rows))
        self.assertEqual(report["observed"], check(host.rows, host.boundaries))
        self.assertEqual(report["boundaries"], host.boundaries)
        self.assertEqual(report["vectors_sha256"], VECTORS)
        self.assertEqual(report["levels"], dict(checked=13959, events=13960))
        self.assertEqual(report["orc"]["samples"], 0)
        self.assertIn("E_TARGET", report["orc"]["diagnostic"])
        self.assertEqual(set(report["hardware"]), {"sv", "v", "rtlil", "gates"})
        for backend in report["hardware"].values():
            self.assertEqual(backend["observations_per_run"], 13959)
            self.assertEqual(backend["engine_storage_bits"], 9624)
            self.assertRegex(backend["sha256"], r"^[a-f0-9]{64}$")
        self.assertEqual({k: tuple(v["first_difference"]) for k, v in report["faults"].items()}, FIRST)
        with TemporaryDirectory() as d:
            self.assertEqual({f.name: digest(f) for f in stage_sources(Path(d))}, report["sources"])
