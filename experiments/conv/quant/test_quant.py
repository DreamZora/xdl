import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import BIAS, FAULTS, MAX33, inputs, quantize
from .__main__ import SOURCE, SPEC, TARGETS, compare, prepare
from ...stage5.runner import edit
from ...stage7d.measure import digest
from ..reference import fixtures


class QuantTests(unittest.TestCase):
    def test_transition_and_remainder_coverage(self):
        rows = list(inputs())
        self.assertEqual(len(rows), len(set(rows)))
        for lane, bias in enumerate(BIAS):
            values = [v for v, n in rows if lane == n]
            self.assertEqual((min(values), max(values)), (-2**31, 2**31-1))
            self.assertEqual({quantize(v, lane) for v in values}, set(range(-128, 128)))
            self.assertEqual({(v + bias) * 3 % 256 for v in values}, set(range(256)))
            # Both floor parities, both signs, exact half and both neighbours.
            for x, expected in ((128, 2), (384, 4), (-128, -2), (-384, -4)):
                self.assertEqual(quantize(x-bias, lane), expected)
                self.assertTrue({x-bias-1, x-bias, x-bias+1} <= set(values))

    def test_all_full_layer_results(self):
        for case in fixtures():
            self.assertEqual(tuple(quantize(v, i % 5) for i, v in enumerate(case.sums)),
                             case.quantized)

    def test_intermediate_and_clipping_boundaries(self):
        lo = (-2**31 + min(BIAS))*3
        hi = (2**31 - 1 + max(BIAS))*3
        self.assertTrue(-2**33 <= lo < -2**32 < 2**32 <= hi < 2**33)
        self.assertLess(3*MAX33, 2**32)
        self.assertGreaterEqual(3*(MAX33+1), 2**32)
        for value, expected in ((10794, 126), (10795, 127), (10880, 127), (-10880, -128)):
            self.assertEqual(quantize(value, 4), expected)

    def test_compare_rejects_wrong_sample_and_missed_fault(self):
        rows = [(-129, 4), (-128, 4)]
        good, bad = "11111110", "11111111"
        compare(rows, [good, bad], "half_up")
        for words in ([bad, good], [good, good], [good, "xxxxxxxx"], [good]):
            with self.assertRaises(ValueError):
                compare(rows, words, "half_up")

    def test_archived_sources_and_coverage(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertEqual(digest(SPEC), report["spec_sha256"])
        self.assertEqual(set(report["faults"]), set(FAULTS))
        self.assertEqual(set(report["engines"]), {"interpreter", "orc"})
        self.assertEqual(set(report["diagnostics"]), {"untyped", "oversize", "reserved"})
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in (None, *FAULTS):
                source = SOURCE.read_text()
                if name:
                    before, after, witnesses, wrong = FAULTS[name]
                    source = edit(source, before, after)
                    rows = [(x, 4) for x in witnesses]
                    result = report["faults"][name]
                    self.assertEqual(result["difference"], dict(
                        sample=2, value=witnesses[1], lane=4,
                        expected=quantize(witnesses[1], 4), actual=wrong))
                else:
                    rows = list(inputs())
                    result = report["baseline"]
                (work / SOURCE.name).write_text(source)
                prepare(work, rows)
                self.assertEqual(result["vectors_sha256"], digest(work / "vectors.jsonl"))
                self.assertEqual(result["source_sha256"], digest(work / SOURCE.name))
                self.assertEqual(result["samples"], len(rows))
                self.assertEqual(result["sat"], "counterexample" if name else "equivalent")
                self.assertEqual(set(result["targets"]), set(TARGETS))
                for artifact in result["targets"].values():
                    self.assertGreater(min(artifact["raw"], artifact["mapped"]), 0)
                    self.assertEqual(len(bytes.fromhex(artifact["sha256"])), 32)
