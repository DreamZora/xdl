from hashlib import sha256
import json
from pathlib import Path
import unittest

from ...stage6a.oracle import vectors_text
from ...syntax.verify_rtl import ROOT
from . import SOURCES
from .__main__ import audit, suite


class TestArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads(Path(__file__).with_name("results.json").read_text())

    def test_vectors_and_audits(self):
        case, lengths = suite()
        self.assertEqual(self.archive["samples"], len(case.vectors))
        self.assertEqual(self.archive["vectors_sha256"], sha256(vectors_text(case).encode()).hexdigest())
        result = audit(case.vectors, lengths)
        self.assertEqual(result, self.archive["coverage"])
        counters = result["tasks"]["protocol"]
        groups = [v for k, v in result["groups"].items() if k not in result["rejected_peers"]]
        self.assertEqual(sum(g["words"]+g["reset_unpaired"] for g in groups),
                         counters["handshakes"]["w"])
        self.assertEqual(sum(g["samples"] for g in groups), counters["samples"])

    def test_artifacts(self):
        files = {Path(f).name: sha256((ROOT/f).read_bytes()).hexdigest() for f in SOURCES}
        mapping = self.archive["mapping"]
        self.assertEqual(files, self.archive["sources"])
        self.assertEqual(files, mapping["sources"])
        self.assertEqual((mapping["children"], mapping["registers"], mapping["state_bits"]),
                         (1, 19, 272))
        self.assertEqual(set(self.archive["engines"]), {"interpreter", "orc"})
        targets = {"sv", "v", "rtlil", "gates"}
        self.assertEqual(set(self.archive["hardware"]), targets)
        self.assertEqual(set(mapping["locations"]), targets)
        for name, stats in self.archive["hardware"].items():
            with self.subTest(name=name):
                self.assertGreater(mapping["locations"][name], 0)
                self.assertEqual(stats["cells"], sum(stats["kinds"].values()))
                self.assertEqual(stats["cells"], stats["flops"]+stats["combinational"]+stats["metadata"])
                self.assertEqual(stats["flops"], mapping["state_bits"])
                self.assertEqual(stats["buffer_bits"], 128)
                self.assertEqual(stats["input_output_paths"], 0)
                self.assertEqual(stats["depth"], sum(stats["path"]["gates"].values()))
                self.assertRegex(stats["sha256"], r"^[0-9a-f]{64}$")
