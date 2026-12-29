"""Verify provenance, state coverage and the full procedural-enable counterexample."""
from collections import Counter
import json
import unittest

from experiments.stage78lang.replay import digest, fingerprint
from . import FORMS, HERE, LIBRARY, WIDTHS, lane, trace
from .__main__ import ARCHIVE, REVISIONS, SOURCE, history
from .hardware import FORMATS, STEPS


def optimistic_hold():
    """Counterfactual model of the emitted 'else if (E)' for the W=8 feedback flops."""
    word, changed = "xxxxxxxx", "x"
    for pins, _ in trace(8):
        if pins["clk"] == "1":
            if pins["rst"] == "1":
                word, changed = "00000000", "0"
            elif pins["apply"] == "0":
                changed = "0"
            else:
                lanes = list(zip(word, pins["data"], pins["mask"], strict=True))
                checks = [lane(*t) for t in lanes]
                if any(bit[1] for bit in checks):
                    changed = "1"
                else:
                    changed = "x" if any(bit[2] for bit in checks) else "0"
                # Change only the update condition, keeping the same change predicate.
                word = "".join(new if mask == "1" else old for old, new, mask in lanes)
        yield dict(word=word, changed=changed)


def signature(states):
    return fingerprint([s["word"] + " " + s["changed"] for s in states])


class MaskEdit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads(ARCHIVE.read_bytes())
        cls.records = cls.archive["submissions"]

    def test_provenance(self):
        history()
        self.assertEqual(self.archive["module"], digest(LIBRARY / "std/XMaskMerge.xdl"))
        self.assertEqual(self.archive["vectors"], json.loads((HERE / "vectors.json").read_bytes()))
        self.assertEqual(set(self.records), set(FORMS))
        for form, record in self.records.items():
            self.assertEqual(record["source"], digest(HERE / form / SOURCE))
            self.assertEqual(record["revisions"], list(REVISIONS[form]))
            notes = (HERE / form / "first.txt").read_text()
            self.assertNotIn("/home/", notes)
            self.assertEqual(set(record["cases"]), {"8", "65"})
            for w, case in record["cases"].items():
                self.assertIn(case["ir"], notes)
                self.assertEqual(case["notice"], form == "reuse" and w == "65")

    def test_coverage(self):
        for w, writes, common in [(8, (43, 163, 111), 63), (65, (91, 348, 163), 240)]:
            rows = list(trace(w))
            self.assertEqual(len(rows), 722 if w == 8 else 1292)
            counts, triples = Counter(), set()
            for (_, old), (pins, new) in zip(rows[::2], rows[1::2], strict=True):
                if pins["rst"] == "1":
                    counts["reset"] += 1
                    self.assertEqual(new, dict(word="0" * w, changed="0"))
                elif pins["apply"] == "0":
                    counts["idle"] += 1
                    self.assertEqual(new, dict(word=old["word"], changed="0"))
                else:
                    counts[new["changed"]] += 1
                    equal = False
                    for a, b, m, y in zip(old["word"], pins["data"], pins["mask"], new["word"], strict=True):
                        triples.add((a, b, m))
                        if a == b and m == "x" and a != "x":
                            self.assertEqual(y, a)
                            equal = True
                    counts["common"] += equal
            self.assertEqual(len(triples), 27)
            self.assertEqual((counts["reset"], counts["idle"], counts["common"]), (9, 35, common))
            self.assertEqual(tuple(counts[k] for k in "01x"), writes)

    def test_mapped_paths(self):
        proofs = 0
        for form, record in self.records.items():
            for w in WIDTHS:
                case = record["cases"][str(w)]
                actual = list(trace(w))
                self.assertEqual(case["events"], len(actual))
                self.assertEqual(set(case["hardware"]), set(FORMATS))
                direct = signature([s for _, s in actual])
                for entry in case["hardware"].values():
                    self.assertEqual(entry["direct"], direct)
                    self.assertEqual(set(entry["stages"]), set(STEPS))
                    self.assertEqual(entry["binary_proofs"], len(STEPS))
                    proofs += entry["binary_proofs"]
                    for stage, record_stage in entry["stages"].items():
                        self.assertEqual(record_stage["costs"]["flops"], w + 1)
                        delta = record_stage["differences"]
                        if form == "reuse" and w == 8 and stage in ("generic", "abc"):
                            self.assertEqual(delta["events"], 280)
                            self.assertEqual(delta["pins"], dict(word=270, changed=30))
                            self.assertEqual(delta["first"]["event"], 8)
                            self.assertEqual(delta["trace"], signature(optimistic_hold()))
                        else:
                            self.assertEqual(delta["events"], 0)
                            self.assertEqual(delta["trace"], direct)
        self.assertEqual(proofs, 96)

    def test_optimism_propagates_into_changed(self):
        source = [out for _, out in trace(8)]
        altered = list(optimistic_hold())
        for name, first, want, got in (("word", 8, "1x1x1x1x", "10101010"), ("changed", 46, "x", "0")):
            errors = [(n, a[name], b[name]) for n, (a, b) in enumerate(zip(source, altered, strict=True), 1)
                      if a[name] != b[name]]
            self.assertEqual(errors[0], (first, want, got))
