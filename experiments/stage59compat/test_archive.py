"""Recompute independent trajectories and check which stages moved into the hard block."""
from hashlib import sha256
import json
import unittest

from .__main__ import BENCH, HERE, MODEL, SOURCE, digest, vectors


class Compatibility(unittest.TestCase):
    def test_evidence(self):
        data = json.loads((HERE / "report.json").read_bytes())
        for key, path in (("source", SOURCE), ("bench", BENCH), ("two", HERE / "two.v")):
            self.assertEqual(data[key], digest(path))
        self.assertEqual(data["model"], MODEL)
        self.assertIn("0.52", data["stock"])
        self.assertIn("0.72", data["updated"])
        ordinary = data["ordinary"]
        failed = dict(signal="SIGSEGV", last_pass="ICE40_DSP")
        self.assertEqual(ordinary["two"], failed)
        self.assertEqual(ordinary["one"]["cells"], {"SB_MAC16": 1})
        self.assertEqual(ordinary["updated"]["cells"], {"SB_MAC16": 1})
        cases = data["cases"]
        self.assertEqual(set(cases), {"1-2-v", "1-2-sv", "1-2-rtlil", "1-3-rtlil", "2-2-rtlil", "2-3-rtlil"})
        for name, case in cases.items():
            mode, stages = map(int, name.split("-")[:2])
            expected = "".join(vectors(mode == 2, stages))
            self.assertEqual(case["vectors"], sha256(expected.encode()).hexdigest())
            self.assertEqual(case["failed"], failed)
            for task in ("keep", "updated"):
                result = case[task]
                internal = task == "updated" and stages == 3
                cells = dict(SB_MAC16=1, SB_DFFSR=32)
                if not internal:
                    cells["SB_DFF"] = 16 * stages
                self.assertEqual(result["cells"], cells)
                self.assertEqual(result["observations"], 3*65567+1)
                flags = result["parameters"]
                for pin in ("A_SIGNED", "B_SIGNED"):
                    self.assertEqual(flags[pin], mode - 1)
                for pin in ("PIPELINE_16x16_MULT_REG1", "PIPELINE_16x16_MULT_REG2"):
                    self.assertEqual(flags[pin], int(internal))
                for pin in ("TOPOUTPUT_SELECT", "BOTOUTPUT_SELECT"):
                    self.assertEqual(flags[pin], 1 if internal else 3)
