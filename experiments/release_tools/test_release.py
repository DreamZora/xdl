"""Do not turn stale builds, skipped tests or a missing delay arc into passing receipts."""
from copy import deepcopy
import unittest

from . import expected, lsp_names, summary, tests, verify


class Receipts(unittest.TestCase):
    def setUp(self):
        self.compiler = "1" * 64
        self.raw = "2" * 64
        self.records = expected(self.compiler, self.raw)
        self.cases = lsp_names()
        self.report = summary(self.compiler, self.raw, self.cases, self.records)

    def test_identity_and_tools(self):
        self.assertEqual(verify(self.report, self.compiler), self.report)
        with self.assertRaises(ValueError):
            verify(self.report, "3" * 64)
        for key in ("compiler", "source_tools", "routed_evidence"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify(dict(self.report, **{key: "4" * 64}), self.compiler)

    def test_missing_or_changed_observation(self):
        for key in self.records:
            with self.subTest(key=key), self.assertRaises(ValueError):
                partial = dict(self.records)
                del partial[key]
                summary(self.compiler, self.raw, self.cases, partial)
        records = deepcopy(self.records)
        records["routed"]["phases"]["initial"]["views"]["fast"]["unannotated"] = 1
        with self.assertRaisesRegex(ValueError, "routed"):
            summary(self.compiler, self.raw, self.cases, records)

    def test_skips_and_duplicates(self):
        for cases in (self.cases[:-1], self.cases[:-1] + self.cases[:1]):
            with self.assertRaises(ValueError):
                verify(dict(self.report, lsp=cases), self.compiler)
        with self.assertRaises(ValueError):
            tests("Ran 22 tests in 3s\nOK (skipped=1)")
