"""Review paired map outputs, exact receipts, first errors and program identities."""
import gzip
import json
import unittest

from experiments.stage79c.edge import blink_source
from . import HERE, adder_source, syntax_cases
from .__main__ import digest, review

BASE = "45262762076ed7edf83254c3781709d6ac3c068b7d2bd9ece5a2adf9944c607c"
TRIAL = "cd712d7c8ca1d2cf8811e571ccda8437e8180917e6ae8dee5b2a8c47b7d3e9f0"


class Evidence(unittest.TestCase):
    def setUp(self):
        self.pair = json.loads(gzip.decompress((HERE / "results.json.gz").read_bytes()))

    def test_comparison(self):
        review(self.pair)
        self.assertEqual(self.pair["programs"], [BASE, TRIAL])
        self.assertNotEqual(BASE, TRIAL)
        for group, source, total, accepted in [
            (self.pair["blink"], blink_source(), 86, 8), (self.pair, adder_source(), 90, 7)
        ]:
            self.assertEqual(group["source"], digest(source))
            self.assertEqual(len(group["outputs"]), 8)
            self.assertEqual(len(group["cases"]), total)
            self.assertEqual(sum(v["result"][0] == 0 for v in group["cases"].values()), accepted)

    def test_malformed_inputs(self):
        rows = {k[7:]: v for k, v in self.pair["cases"].items() if k.startswith("syntax/")}
        self.assertEqual(len(rows), 39)
        for name, content, opts, error in syntax_cases():
            actual = rows.pop(name)
            data = content.encode() if isinstance(content, str) else content
            self.assertEqual(actual["input"], digest(data))
            self.assertEqual(actual["opts"], opts)
            self.assertEqual(actual["expected"], error)
            self.assertEqual(actual["result"][:2], [1, ""])
            self.assertIn(error, actual["result"][2])
        self.assertEqual(rows, {})

    def test_reject_edited_first_error(self):
        row = self.pair["cases"]["syntax/duplicate_space"]
        row["result"][2] = row["result"][2].replace("column 2", "column 3")
        with self.assertRaisesRegex(ValueError, "changed baseline"):
            review(self.pair)
