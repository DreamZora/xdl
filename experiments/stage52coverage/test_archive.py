import json
from unittest import TestCase
from .checks import HERE, verify


class ArchiveTest(TestCase):
    def test_results(self):
        verify(json.loads((HERE/"results.json").read_bytes()))

    def test_reject_conflation(self):
        results = json.loads((HERE/"results.json").read_bytes())
        results["cases"]["blackbox"]["coverage"]["selected_checks_passed"] = True
        with self.assertRaisesRegex(ValueError, "blackbox coverage"):
            verify(results)
