"""Verify the archived stimulus and intentionally damaged DmaPlan responses."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

from ...example_history import ROOT
from . import BASE
from .planner import cases, expectation, vectors, verify


class Planner(unittest.TestCase):
    def test_archive_and_coverage(self):
        saved = json.loads(Path(__file__).with_name("planner.json").read_text())
        commands = list(cases())
        self.assertEqual(len(commands), len({args for _, args in commands}))
        self.assertLess(len(commands), 30000)
        self.assertEqual(len(commands), saved["samples"])
        self.assertEqual(sha256(vectors(commands).encode()).hexdigest(), saved["vectors_sha256"])
        source = ROOT / "examples/dma/DmaPlan.xdl"
        self.assertEqual(sha256(source.read_bytes()).hexdigest(), saved["source_sha256"])
        for group in ("adjacent", "reverse_end"):
            self.assertEqual({n for name, (_, _, n) in commands if name == group}, set(range(1, 4097)))
        self.assertEqual(set(saved["count_histogram"]), {str(n) for n in range(1, 17)})
        self.assertEqual(sum(saved["count_histogram"].values()), saved["legal"])
        self.assertEqual(saved["legal"] + saved["rejected"], len(commands))
        digest = sha256()
        for _, args in commands:
            digest.update(bytes(expectation(*args).values()))
        self.assertEqual(digest.hexdigest(), saved["checked_outputs_sha256"])

    def setUp(self):
        self.commands = [("page", (BASE, BASE+0x1ffc, 7)),
                         ("tail", (BASE, BASE+0x2000, 7)),
                         ("wrap", (0xfffffffc, BASE, 8))]
        self.rows = [
            dict(sample=1, before=None, after=dict(legal=1, count=4, beats_m1=0, mask=15)),
            dict(sample=2, before=None, after=dict(legal=1, count=7, beats_m1=1, mask=7)),
            dict(sample=3, before=None, after=dict(legal=0, count=0, beats_m1=0, mask=0)),
            dict(samples=3, checked=0, engine="interpreter", status="ok"),
        ]

    def check(self):
        return verify(self.commands, "\n".join(map(json.dumps, self.rows)))

    def test_ignore_rejected_payload_only(self):
        clean = self.check()
        self.rows[2]["after"].update(count=16, beats_m1=3, mask=15)
        self.assertEqual(self.check(), clean)
        self.rows[2]["after"]["legal"] = 1
        with self.assertRaisesRegex(ValueError, "sample 3 legal"):
            self.check()

    def test_first_error_for_every_legal_output(self):
        for field, bad in (("legal", True), ("count", 8), ("beats_m1", 2), ("mask", 15)):
            output = self.rows[1]["after"]
            old = output[field]
            output[field] = bad
            with self.assertRaisesRegex(ValueError, f"sample 2 {field}"):
                self.check()
            output[field] = old

    def test_truncation_or_wrong_engine(self):
        self.rows[-1]["engine"] = "orc"
        with self.assertRaisesRegex(ValueError, "completion"):
            self.check()
        self.rows.pop()
        with self.assertRaisesRegex(ValueError, "samples and completion"):
            self.check()
