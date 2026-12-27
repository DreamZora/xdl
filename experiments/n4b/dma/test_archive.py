from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from ...n4a.engine.hardware import TARGETS
from ...r6c.protocol import check
from ...stage6a.oracle import vectors_text
from ...stage7d.measure import digest
from . import GRAPH, SOURCE, stage_sources
from .audit import check as audit
from .vectors import suite


class TestArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(Path(__file__).with_name("results.json").read_text())

    def test_sources_and_replay(self):
        report = self.report
        with TemporaryDirectory() as tmp:
            files = stage_sources(Path(tmp))
            self.assertEqual({f.name: digest(f) for f in files}, report["sources"])
        rows, starts = suite()
        self.assertEqual((report["samples"], report["starts"]), (len(rows), starts))
        self.assertEqual(report["protocol"], check(rows))
        self.assertEqual(report["effects"], audit(rows, starts))
        self.assertEqual(report["vectors_sha256"],
                         sha256(vectors_text(SimpleNamespace(vectors=rows)).encode()).hexdigest())
        faults = json.loads(Path(__file__).with_name("faults.json").read_text())
        self.assertEqual(faults["compiler"], report["compiler"])
        self.assertEqual(faults["source"], report["sources"][SOURCE.name])
        self.assertEqual(faults["vectors_sha256"], report["vectors_sha256"])

    def test_hardware(self):
        self.assertEqual(set(self.report["hardware"]), set(TARGETS))
        for name, record in self.report["hardware"].items():
            with self.subTest(target=name):
                self.assertEqual(record["observations_per_run"], 2*self.report["samples"]-1)
                self.assertEqual(record["raw"]["definitions"], len(GRAPH))
                self.assertEqual(record["raw"]["engine_bits"], 9624)
                self.assertEqual(len(set(record["raw"]["queue"])), 8)
                self.assertGreater(record["mapped"]["flops"], 9624)
                self.assertGreater(record["mapped"]["cells"], record["mapped"]["flops"])
                self.assertRegex(record["sha256"], r"^[0-9a-f]{64}$")
