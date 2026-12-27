"""Checks against saved programs without requiring compiler or HDL tools."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage7d.measure import digest
from .. import project
from ..run import EXIT_EDGE
from .report import validate

HERE = Path(__file__).resolve().parent


class PollingArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hardware = json.loads((HERE/"results.json").read_bytes())
        cls.record = cls.hardware["profiles"]["poll"]

    def test_program(self):
        validate(self.record)
        sw = json.loads((HERE.parent/"results.json").read_bytes())
        trace = self.record["trace"]
        self.assertEqual(trace["execution"], EXIT_EDGE)
        self.assertEqual(trace["execution"], sw["exit_edge"])
        self.assertEqual(trace["vectors_sha256"], sw["vectors_sha256"])
        self.assertEqual(trace["signals"], project.OUTPUTS)
        with TemporaryDirectory() as tmp:
            project.prepare(Path(tmp))
            path = Path(tmp)/"project.json"
            self.assertEqual(self.record["source"]["project_sha256"], digest(path))
            self.assertEqual(json.loads(path.read_bytes()), sw["manifest"])
        for item in self.record["results"].values():
            self.assertEqual(item["raw"]["ram_sha256"], sw["layout"]["initial_sha256"])

    def test_two_binaries(self):
        reset = json.loads((HERE/"reset.json").read_bytes())
        self.assertEqual(reset["baseline_sha256"], self.hardware["tools"]["compiler_sha256"])
        self.assertNotEqual(reset["baseline_sha256"], reset["candidate_sha256"])
        poll = reset["profiles"]["poll"]
        self.assertEqual(poll["project_sha256"], self.record["source"]["project_sha256"])
        self.assertEqual(poll["outputs"], {
            k: {key: r["export"][key] for key in ("bytes", "sha256")}
            for k, r in self.record["results"].items()})

    def test_partial_not_full(self):
        with self.assertRaisesRegex(ValueError, "incomplete replay"):
            altered = json.loads(json.dumps(self.record))
            altered["results"]["gates"]["replayed"]["mapped"] -= 1
            validate(altered)
        with self.assertRaisesRegex(ValueError, "round trip"):
            absent = json.loads(json.dumps(self.record))
            del absent["results"]["gates"]["roundtrip"]["raw"]
            validate(absent)
        with self.assertRaisesRegex(ValueError, "banks or ports"):
            aliased = json.loads(json.dumps(self.record))
            aliased["results"]["v"]["raw"]["memories"]["ScratchRam"]["cells"]["reads"] += 1
            validate(aliased)
