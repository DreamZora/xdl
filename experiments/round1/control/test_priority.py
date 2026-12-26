"""Verify the independent declarative expansions and saved hardware results."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

from ...stage7d.measure import digest
from .priority import ordered_bit, render, sticky_bit

DUT = Path(__file__).with_name("Launch.xdl")


class StatusPriority(unittest.TestCase):
    def test_library_matches_source_and_its_mutation(self):
        source = DUT.read_text()
        self.assertEqual(render(source), source)
        self.assertEqual(render(source, reverse_success=True), source.replace(
            "succeeded | (success & !dismiss)", "(succeeded | success) & !dismiss"))
        self.assertEqual([i for i, (a, b) in enumerate(zip(source.splitlines(),
                          render(source, True).splitlines(), strict=True), 1) if a != b], [30, 31])
        with self.assertRaisesRegex(ValueError, "one driver of success"):
            render(source.replace("next success", "next removed"))

    def test_reject_ambiguous_order_and_non_bit(self):
        with self.assertRaisesRegex(ValueError, "select set or clear"):
            sticky_bit("q", set_when="a", clear_when="b", wins="")
        with self.assertRaisesRegex(ValueError, "q: repeated guard a"):
            ordered_bit("q", ("a", 0), ("a", 1))
        with self.assertRaisesRegex(ValueError, "q: expected a bit"):
            ordered_bit("q", ("a", 2))
        with self.assertRaisesRegex(ValueError, "q: missing updates"):
            ordered_bit("q")

    def test_paired_runs(self):
        a, b = [json.loads(DUT.with_name(path).read_text()) for path in ("report.json", "ordered.json")]
        self.assertEqual(a["paths"], 10)
        for key in ("samples", "details", "engines", "paths", "tools"):
            self.assertEqual(a[key], b[key])
        self.assertEqual(a["design"]["mapping"]["sources"], {DUT.name: digest(DUT)})
        self.assertEqual(b["design"]["mapping"]["sources"],
                         {DUT.name: sha256(render(DUT.read_text(), True).encode()).hexdigest()})
        self.assertEqual(a["design"]["vectors_sha256"], b["design"]["vectors_sha256"])
        self.assertEqual(len(a["faults"]), 6)
        self.assertEqual(a["faults"].keys(), b["faults"].keys())
        for name, result in a["faults"].items():
            for key in ("first_difference", "line", "diagnostic"):
                self.assertEqual(result[key], b["faults"][name][key])
