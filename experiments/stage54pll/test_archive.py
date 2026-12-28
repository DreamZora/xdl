"""Archive and failure classification without external tools."""
import json
from unittest import TestCase

from .audit import HERE, verify


class ArchiveTest(TestCase):
    def setUp(self):
        self.result = json.loads((HERE/"results.json").read_bytes())

    def test_archive(self):
        verify(self.result)
        self.assertEqual(set(self.result["lock"]["packages"]["lab.pll"]["files"]),
                         {"LabPll.sv", "adapter.py", "package.toml", "primitive.toml"})
        errors = self.result["rejected"]
        self.assertEqual((errors["wrong_pin"], errors["wrong_sink"], errors["wrong_report"]),
                         ("E_CLOCK_BINDING", "E_PIN_BINDING", "E_CLOCK_REPORT"))
        self.assertEqual((errors["no_unlock"], errors["late"], errors["extra"]),
                         ("E_EVENT LOCK 2", "E_EVENT RISE 2", "E_EVENT RISE 17"))

    def test_sink_wire(self):
        self.result["independent"]["clock_check"]["endpoints"]["sink/pulse"] = "reference"
        with self.assertRaisesRegex(ValueError, "independent pins"):
            verify(self.result)

    def test_missing_last_edge(self):
        self.result["historical"]["events"]["FALL"].pop()
        with self.assertRaisesRegex(ValueError, "9b events"):
            verify(self.result)

    def test_unsupported_claim(self):
        self.result["independent"]["clock_check"]["path_analysis"] = "pass"
        with self.assertRaisesRegex(ValueError, "invalid coverage claim"):
            verify(self.result)
