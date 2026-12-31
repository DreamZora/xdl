import json
import unittest
from collections import Counter
from pathlib import Path

from ...example_history import ROOT as HISTORY
from ..storage.oracle import cases, word
from ..storage.__main__ import FAULTS
from .runner import corpus_digest, edit, first_unknown, observed
from .trace import project


class Checks(unittest.TestCase):
    def test_archived_corpus(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertFalse(report["quick"])
        self.assertEqual(set(report["configs"]), {case.name for case in cases()})
        self.assertEqual(report["faults"], {k: list(v[-1]) for k, v in FAULTS.items()})
        self.assertEqual(len(FAULTS), 8)
        for case in cases():
            rows = case.rows()
            archived = report["configs"][case.name]
            source = case.source(HISTORY / "examples/storage", suffix=".xdl")
            self.assertEqual(archived["corpus_sha256"], corpus_digest(source, case.params, rows))
            self.assertEqual(archived["samples"], len(rows))
            self.assertEqual(archived["sim_rejected_at"], first_unknown(rows, case.ports[1]))

    def test_implicit_rejection_boundary(self):
        rejected = Counter()
        samples = Counter()
        for case in cases():
            rows = case.rows()
            rejected[case.mode, first_unknown(rows, case.ports[1])] += 1
            samples[case.top] += len(rows)
        self.assertEqual(rejected, {("fifo", None): 21, ("read_old", 2): 15,
                                    ("read_new", 2): 15, ("read_now", 1): 15})
        self.assertEqual(samples, dict(Fifo=7230, Ram=5391))

    def test_implicit_unknown_before_and_after(self):
        rows = [dict(before=None, after=dict(q=word(0, 255))),
                dict(before=dict(q=word(1, 1)), after=dict(q=word(0, 255)))]
        self.assertEqual(first_unknown(rows, dict(q=8)), 2)
        rows[0]["after"]["q"] = word(0, 254)
        self.assertEqual(first_unknown(rows, dict(q=8)), 1)

    def test_selector_loses_only_disagreement(self):
        masked = observed(word(0x51, 0x55))
        self.assertEqual(masked["swapped"], word(0x15, 0x55))
        self.assertEqual(masked["chosen"], word(7, 0xf7))
        self.assertEqual(observed(word(0, 2))["chosen"], word(7, 255))
        self.assertEqual(observed(word(2, 2))["chosen"], word(15, 255))
        widths = dict(q=8, bit0=1, bit1=1, swapped=8, chosen=8)
        self.assertEqual(project(masked, widths),
                         dict(q=None, bit0=1, bit1=None, swapped=None, chosen=None))

    def test_edits_are_unique(self):
        for source in ("", "rr"):
            with self.assertRaises(ValueError):
                edit(source, "r", "l")
