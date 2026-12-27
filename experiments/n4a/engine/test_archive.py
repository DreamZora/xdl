from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from ...stage6a.oracle import vectors_text
from ...stage7d.measure import digest
from . import GRAPH, stage_sources
from .faults import FAULTS
from .hardware import TARGETS
from .vectors import audit, suite


class TestArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(Path(__file__).with_name("results.json").read_text())

    def test_samples(self):
        rows, starts = suite()
        report = self.report
        self.assertEqual((report["samples"], report["starts"]), (len(rows), starts))
        self.assertEqual(report["runs"], audit(rows, starts))
        self.assertEqual(report["vectors_sha256"],
                         sha256(vectors_text(SimpleNamespace(vectors=rows)).encode()).hexdigest())
        self.assertEqual(set(report["faults"]), set(FAULTS))
        for name, (_, _, fault) in FAULTS.items():
            self.assertEqual(report["faults"][name]["first_difference"], list(fault))
            sample, _, pin, want, bad = fault
            self.assertEqual(rows[sample-1][1][pin], want)
            self.assertNotEqual(want, bad)

    def test_sources_and_storage(self):
        with TemporaryDirectory() as tmp:
            files = stage_sources(Path(tmp))
            self.assertEqual({f.name: digest(f) for f in files}, self.report["sources"])
        self.assertEqual(set(self.report["hardware"]), set(TARGETS))
        for name, record in self.report["hardware"].items():
            with self.subTest(target=name):
                self.assertEqual(record["observations_per_run"], 2*self.report["samples"]-1)
                self.assertEqual(record["raw"]["definitions"], len(GRAPH))
                self.assertEqual(record["raw"]["engine_bits"], 9624)
                self.assertEqual(len(set(record["raw"]["queue"])), 8)
                self.assertGreater(record["mapped"]["flops"], 9624)
