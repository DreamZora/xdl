"""Independent smoke files, event ordering, coverage and archived provenance."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..stage78mask import BEFORE as MASK_BEFORE
from ..legacy_release import ROOT as V1
from .cases import EXAMPLES, FAULTS, TRIAL, meter, panel, plans, widen
from .replay import FORMATS, install, paths


class Contracts(unittest.TestCase):
    def test_examples(self):
        for case in (widen(), panel(4), meter(10, 8)):
            path = V1 / EXAMPLES / (case.name + ".jsonl")
            self.assertEqual(path.read_text().splitlines(),
                             vectors_text(case.design).splitlines()[:case.short])

    def test_independent_channels(self):
        rows = panel(4).design.vectors
        self.assertEqual(rows[1][1], dict(power_pending=1, thermal_pending=0))
        self.assertEqual(rows[2][1], dict(power_pending=1, thermal_pending=15))
        self.assertEqual(rows[3][1], dict(power_pending=0, thermal_pending=1))
        self.assertEqual(rows[6][1], dict(power_pending=0, thermal_pending=0))

    def test_delivery(self):
        rows = meter(10, 8).design.vectors
        self.assertEqual([after["pending"] for _, after, _ in rows[:7]], [0, 0, 0, 1, 3, 1, 0])
        self.assertEqual(rows[2][1], rows[2][2])  # blocked, not delivered
        self.assertEqual((rows[3][2]["sample_out"], rows[3][1]["sample_out"]), (127, 128))
        self.assertEqual((rows[4][2]["clipped"], rows[4][1]["clipped"]), (1, 0))
        self.assertEqual(rows[8][1]["pending"], 0)  # reset won over a ready sink


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(Path(__file__).with_name("results.json").read_text())

    def test_inventory(self):
        self.assertFalse(self.data["quick"])
        self.assertEqual(self.data["inventory"], {str(TRIAL): 8, str(EXAMPLES / "Widen.xdl"): 9,
                                                 str(EXAMPLES / "AlarmPanel.xdl"): 12,
                                                 str(EXAMPLES / "AudioMeter.xdl"): 15})
        self.assertEqual(self.data["examples"], {"Widen": 4, "AlarmPanel": 8, "AudioMeter": 10})
        self.assertIn("E_VISIBILITY", self.data["negatives"]["private"])
        self.assertIn("E_IMPORT", self.data["negatives"]["missing"])
        self.assertIn("E_STALE_MAP", self.data["relocation"]["stale"])
        self.assertEqual(set(self.data["relocation"]["unchanged"]), set(FORMATS))
        self.assertEqual(len(self.data["cases"]), 9)

    def test_results(self):
        observed = 0
        for case, mutated in plans():
            key = case.key + ("_fault" if mutated else "")
            with self.subTest(case=key), TemporaryDirectory() as tmp:
                work = Path(tmp)
                install(work)
                (work / "stdlib/trial/XMaskMerge.xdl").write_bytes(MASK_BEFORE.read_bytes())
                result = self.data["cases"][key]
                if mutated:
                    file, old, new, fault = FAULTS[case.name]
                    path = work / file
                    path.write_text(edit(path.read_text(), old, new))
                    self.assertEqual(result["first_difference"], list(fault))
                else:
                    self.assertIsNone(result["first_difference"])
                    observed += result["samples"]
                (work / "vectors.jsonl").write_text(vectors_text(case.design))
                self.assertEqual(result["vectors"], digest(work / "vectors.jsonl"))
                self.assertEqual(result["samples"], len(case.design.vectors))
                self.assertEqual(result["paths"], paths(case))
                self.assertEqual(result["state_bits"], case.bits)
                status = "detected" if mutated else "passed"
                self.assertEqual(result["engines"], dict(interpreter=status, orc=status))
                self.assertEqual(set(result["hardware"]), set(FORMATS))
                for target in FORMATS:
                    self.assertGreater(result["locations"][target], 0)
                    if not mutated:
                        self.assertEqual(result["hardware"][target]["flops"], case.bits)
                sources = result["sources"]
                self.assertEqual(len(sources), self.data["inventory"][str(case.path)])
                self.assertTrue(case.sources | case.declarations <= {Path(p) for p in sources})
                for source, fingerprint in sources.items():
                    self.assertEqual(fingerprint, digest(work / source))
        self.assertEqual(observed, 1600)
