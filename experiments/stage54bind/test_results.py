import json
import unittest

from . import HERE
from .__main__ import audit


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.result = json.loads((HERE/"results.json").read_text())

    def test_saved_evidence(self):
        audit(self.result)

    def test_misdirected_data(self):
        net = self.result["Bank"]["ice40"]["net"]
        net["cells"]["left.stage.physical"]["pins"]["D"] = net["ports"]["d_r"]
        with self.assertRaisesRegex(ValueError, "wrong pins"):
            audit(self.result)

    def test_misconfigured_compensation(self):
        cells = self.result["Rewired"]["ice40"]["net"]["cells"]
        driver = cells["first.stage.physical"]["pins"]["E"]
        gate, = [c for c in cells.values() if c["pins"].get("O") == driver]
        gate["init"] = 0
        with self.assertRaisesRegex(ValueError, "wrong LUT"):
            audit(self.result)

    def test_incomplete_direct(self):
        self.result["Bank"]["direct"]["mapped"]["l"]["mismatches"].pop()
        with self.assertRaisesRegex(ValueError, "mapped replay"):
            audit(self.result)

    def test_same_name_alias(self):
        result = self.result["same_name"]
        result["selected"] = result["untouched"]
        with self.assertRaisesRegex(ValueError, "same-name collision"):
            audit(self.result)

    def test_stale_location(self):
        self.result["Rewired"]["lab"]["sites"]["Rewired.first.stage"]["call"]["column"] += 1
        with self.assertRaisesRegex(ValueError, "stale site"):
            audit(self.result)
