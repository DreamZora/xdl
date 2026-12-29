"""Check transaction conservation and the frozen holdout run without invoking EDA tools."""
from hashlib import sha256
import json
import unittest

from ...stage6a.oracle import vectors_text
from ...stage7d.measure import digest
from experiments.legacy_release import ROOT
from .__main__ import FORMATS, HERE, MODES, TOP, implementation
from .oracle import FAULT, trace


class CreditPackets(unittest.TestCase):
    def test_conservation(self):
        case, counts = trace()
        self.assertEqual(counts, dict(accepted=512, cancelled_words=2, delivered=768, stalled=636))
        outstanding, cancelled, seen = None, [], set()
        for inputs, after, before in case.vectors:
            self.assertEqual(before["valid_out"], int(outstanding is not None))
            if inputs["rst"]:
                if outstanding is not None:
                    cancelled.append(outstanding)
                outstanding = None
            elif before["valid_out"]:
                if inputs["ready_out"]:
                    byte = before["data_out"]
                    sent = byte - 256 if byte >= 128 else byte
                    self.assertEqual(sent, min(127, max(-128, outstanding)))
                    outstanding -= sent
                    self.assertEqual(before["more"], int(outstanding != 0))
                    if outstanding == 0:
                        outstanding = None
                else:
                    self.assertEqual(before, after)
            elif inputs["valid_in"]:
                self.assertEqual(before["ready_in"], 1)
                outstanding = inputs["returned"] - inputs["used"]
                seen.add(outstanding)
            self.assertEqual(after["ready_in"], int(outstanding is None))
        self.assertEqual(seen, set(range(-255, 256)))
        self.assertEqual(cancelled, [128])
        self.assertIsNone(outstanding)

    def test_archive(self):
        path = HERE / "results.json"
        self.assertEqual(digest(path), "3b52b654c938c103315a650a935762ff47295e2255a8973631c1ab57b13955a0")
        report = json.loads(path.read_bytes())
        case, counts = trace()
        self.assertEqual(report["counts"], counts)
        self.assertEqual(report["samples"], len(case.vectors))
        self.assertEqual(report["vectors"], sha256(vectors_text(case).encode()).hexdigest())
        self.assertEqual(set(report["cases"]), set(MODES))
        for mode, row in report["cases"].items():
            text, graph = implementation(mode)
            self.assertEqual(row["sources"][TOP], sha256(text.encode()).hexdigest())
            for src, tag in row["sources"].items():
                if src != TOP:
                    self.assertEqual(tag, digest(ROOT / src))
            self.assertEqual(set(row["paths"].values()), set(graph))
            self.assertEqual(set(row["engines"]), {"interpreter", "orc"})
            for observed in row["engines"].values():
                self.assertEqual(observed, dict(first=list(FAULT), at=[22, 33]) if mode == "fault"
                                 else dict(checked=len(case.vectors)))
            self.assertEqual(set(row["products"]), set(FORMATS))
            for fmt, result in row["products"].items():
                self.assertEqual(result["checked"], "first" if mode == "fault" else len(case.vectors))
                if mode != "fault":
                    expected = (100, 14) if fmt == "gates" else (154, 15)
                    self.assertEqual(result["cost"], dict(flops=10, ready_depth=None,
                                                        combinational=expected[0], depth=expected[1]))
