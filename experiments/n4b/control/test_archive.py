"""Check the archived tool evidence against current schedules, including every injected source."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from ...r6c.shared.__main__ import coverage
from ...stage6a.oracle import vectors_text
from ...stage7d.measure import digest
from . import stage_sources
from .__main__ import CONTROL, PAGE
from .vectors import IMAGE, control, memory


class TestArchive(unittest.TestCase):
    def test_evidence(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        cfg, ram = report["control"], report["ram"]
        rows, counts = control()
        data = list(memory())
        self.assertEqual(counts, cfg["coverage"])
        self.assertEqual(coverage(data), ram["coverage"])
        self.assertEqual(sha256(IMAGE).hexdigest(), ram["initial_sha256"])
        final = b"".join(a["probe"].to_bytes(4, "little") for p, a, _ in data if p["scan"])
        self.assertEqual(sha256(final).hexdigest(), ram["final_sha256"])
        self.assertIn("E_TARGET", ram["orc"]["diagnostic"])
        self.assertEqual(ram["orc"]["samples"], 0)
        with TemporaryDirectory() as tmp:
            c, r = stage_sources(Path(tmp))
            self.assertEqual(cfg["mapping"]["sources"], {c.name: digest(c)})
            self.assertEqual(ram["source_sha256"], digest(r))
        for result, trace, faults in ((cfg, rows, CONTROL), (ram, data, PAGE)):
            text = vectors_text(SimpleNamespace(vectors=trace))
            self.assertEqual(sha256(text.encode()).hexdigest(), result["vectors_sha256"])
            self.assertEqual(result["faults"].keys(), faults.keys())
            for name, entry in result["faults"].items():
                self.assertEqual(tuple(entry["first_difference"]), faults[name][-1])
        for item in [cfg, *cfg["faults"].values()]:
            self.assertEqual(set(item["hardware"]), {"sv", "v", "rtlil", "gates"})
        for design in cfg["hardware"].values():
            self.assertEqual((design["flops"], design["all"]["paths"]), (137, 0))
