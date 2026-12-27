"""Link all four raw and mapped runs to the software-side program audits."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...n4a.hardware.report import validate
from ...stage7d.measure import digest
from ..generate import OUTPUTS, materialize
from .__main__ import PROFILES

HERE = Path(__file__).resolve().parent


class SharedArchive(unittest.TestCase):
    def test_four_programs(self):
        hw = json.loads((HERE/"results.json").read_bytes())
        sw = json.loads((HERE.parent/"results.json").read_bytes())
        reset = json.loads((HERE/"reset.json").read_bytes())
        self.assertEqual(hw["tools"]["compiler_sha256"], sw["tools"]["xdl_sha256"])
        self.assertEqual(reset["baseline_sha256"], hw["tools"]["compiler_sha256"])
        self.assertNotEqual(reset["candidate_sha256"], reset["baseline_sha256"])
        self.assertEqual(set(hw["profiles"]), set(PROFILES))
        traces = set()
        for key, record in hw["profiles"].items():
            with self.subTest(profile=key):
                validate(record)
                software = sw["projects"][key]
                trace = record["trace"]
                self.assertEqual(trace["execution"], software["samples"])
                self.assertEqual(trace["scan"], software["scan"])
                self.assertEqual(trace["vectors_sha256"], software["vectors_sha256"])
                self.assertEqual(trace["signals"], OUTPUTS)
                traces.add(trace["trace_sha256"])
                with TemporaryDirectory() as tmp:
                    materialize(Path(tmp), key)
                    self.assertEqual(digest(Path(tmp)/"project.json"), software["manifest_sha256"])
                saved = reset["profiles"][key]
                self.assertEqual(record["source"]["project_sha256"], software["manifest_sha256"])
                self.assertEqual(saved["project_sha256"], software["manifest_sha256"])
                for name, item in record["results"].items():
                    self.assertEqual(item["raw"]["rom_sha256"], software["firmware_sha256"])
                    for field in ("sha256", "bytes"):
                        self.assertEqual(saved["outputs"][name][field], item["export"][field])
        self.assertEqual(len(traces), len(PROFILES))
