"""Verify the independent declarative expansions and saved hardware results."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

from ...evidence import read_bytes
from .priority import ordered_bit, render, sticky_bit

DUT = Path(__file__).with_name("Launch.xum")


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
        original = read_bytes("7eaade1561958400400f575d9ec6ba538c078b1ab2cece05d7929679ddc88bf1",
                              "experiments/round1/control/Launch.xdl")
        self.assertEqual(DUT.read_bytes(), original)
        self.assertEqual(a["design"]["mapping"]["sources"], {"Launch.xdl": sha256(original).hexdigest()})
        self.assertEqual(b["design"]["mapping"]["sources"],
                         {"Launch.xdl": sha256(render(original.decode(), True).encode()).hexdigest()})
        self.assertEqual(a["design"]["vectors_sha256"], b["design"]["vectors_sha256"])
        self.assertEqual(len(a["faults"]), 6)
        self.assertEqual(a["faults"].keys(), b["faults"].keys())
        for name, result in a["faults"].items():
            for key in ("first_difference", "line", "diagnostic"):
                self.assertEqual(result[key], b["faults"][name][key])
