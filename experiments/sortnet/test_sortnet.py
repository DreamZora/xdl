"""Offline checks. Exercise the scheduling and ordering oracle independently."""
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import unittest

from ..baselines.runner import interface
from ..holdout import recorded
from ..stage6a.oracle import vectors_text
from . import oracle

TOP = Path(__file__).resolve().parents[2] / oracle.SOURCES[0]


def lanes(value):
    return [(value >> (4*i)) & 15 for i in range(8)]


class SortNet(unittest.TestCase):
    def test_published_packets(self):
        for name, key, tag in (("short", 4, 4), ("asymmetric", 3, 6)):
            rows = [json.loads(line) for line in TOP.with_name(f"{name}.jsonl").read_text().splitlines()]
            self.assertEqual(rows[0]["inputs"]["rst"], 1)
            for i, row in enumerate(rows):
                expected = dict.fromkeys(oracle.OUTPUTS, 0)
                if i >= 2 and not any(r["inputs"]["rst"] for r in rows[i-2:i+1]):
                    packet = rows[i-2]["inputs"]
                    if packet["valid_in"]:
                        expected = oracle.result(packet, key, tag)
                self.assertEqual(row["expect"], expected, (name, i + 1))

    def test_vectors_and_saved_inputs(self):
        rows, stats = oracle.suite()
        saved = json.loads(Path(__file__).with_name("results.json").read_text())
        vectors = vectors_text(interface(oracle, rows))
        self.assertEqual(stats, saved["details"])
        self.assertEqual(len(rows), saved["edges"])
        self.assertEqual(sha256(vectors.encode()).hexdigest(), saved["design"]["vectors_sha256"])
        for name, sha in saved["design"]["mapping"]["sources"].items():
            self.assertEqual(sha256(recorded(TOP.with_name(name))).hexdigest(), sha)

    def test_all_binary_patterns(self):
        observed = {tuple(lanes(p["keys_in"])[:p["size_in"]])
                    for p, _, _ in oracle.suite()[0] if p["valid_in"] and not p["rst"]}
        required = {keys for n in range(9) for keys in product((0, 15), repeat=n)}
        self.assertEqual(len(required), 511)
        self.assertFalse(required - observed)

    def test_three_beats_and_stability(self):
        rows, _ = oracle.suite()
        for i, (_, output, prior) in enumerate(rows):
            if i:
                self.assertEqual(prior, rows[i-1][1])
            accepted = i >= 2 and not any(p["rst"] for p, _, _ in rows[i-2:i+1])
            if not accepted or not rows[i-2][0]["valid_in"]:
                self.assertFalse(any(output.values()))
                continue
            pins = rows[i-2][0]
            n = pins["size_in"]
            self.assertEqual((output["valid_out"], output["size_out"]), (1, n))
            before = list(zip(lanes(pins["keys_in"]), lanes(pins["tags_in"])))[:n]
            after = list(zip(lanes(output["keys_out"]), lanes(output["tags_out"])))
            self.assertEqual(after[n:], [(0, 0)]*(8-n))
            self.assertEqual(Counter(before), Counter(after[:n]))
            self.assertTrue(all(a[0] <= b[0] for a, b in zip(after[:n], after[1:n])))
            for key, _ in before:
                self.assertEqual([tag for k, tag in before if k == key],
                                 [tag for k, tag in after[:n] if k == key])

    def test_mutation_locations(self):
        saved = json.loads(Path(__file__).with_name("results.json").read_text())
        for name, (file, old, new, fault) in oracle.FAULTS.items():
            source = TOP.with_name(file).read_text()
            self.assertEqual(source.count(old), 1)
            self.assertNotEqual(old, new)
            recorded = saved["faults"][name]
            self.assertEqual(tuple(recorded["first_difference"]), fault)
            self.assertEqual(source[:source.index(old)].count("\n")+1, recorded["line"])
            self.assertEqual(set(recorded["hardware"]), {"sv", "v", "rtlil", "gates"})
