"""Offline checks for boundaries, independent stimuli, and the fixed report."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from .__main__ import label
from .cases import WIDTHS, load, plans, samples
from .hardware import FORMATS, REFERENCE, SYNTH
from .tree import generate


class Selection(unittest.TestCase):
    def test_inputs(self):
        for w in WIDTHS:
            with self.subTest(width=w):
                rows = samples(w).vectors
                if w <= 3:
                    self.assertEqual(len(set(tuple(p.values()) for p, _ in rows)), 1 << (3*w))
                for pins, out in rows:
                    active = (pins["prior"] & ~pins["mask"]) | (pins["replacement"] & pins["mask"])
                    self.assertEqual(out["valid"], int(active != 0))
                    self.assertEqual(out["changed"], int(active != pins["prior"]))
                    self.assertEqual(out["multiple"], int(active.bit_count() >= 2))
                    self.assertLessEqual(out["selected"].bit_count(), 1)
                    if active:
                        self.assertTrue(out["selected"] & active)
                        self.assertEqual((out["selected"]-1) & active, 0)
                    else:
                        self.assertEqual(out["selected"], 0)

    def test_prefix_ranges(self):
        for w in range(1, 129):
            for n in (2, 4, 8, 16, 32, 64):
                trim = n * ((w + 127 - n).bit_length() - 7)
                self.assertEqual(trim, n if w > n else 0)
                self.assertIn(w-trim, range(1, 129-n))

    def test_generator(self):
        for bad in (-1, 0, True, 2.5):
            with self.assertRaises(ValueError):
                generate(bad)
        for w in WIDTHS:
            text = generate(w)
            self.assertEqual(text.count("bit_at(req,"), w)
            self.assertEqual(text.count("let word"), w-1)
            self.assertIn(f"where W == {w} ", text)
            self.assertNotIn("reg ", text)


class Report(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(Path(__file__).with_name("results.json").read_text())
        cls.rows = cls.data["cases"]

    def test_sources_and_cases(self):
        self.assertFalse(self.data["quick"])
        self.assertEqual(self.data["reference"], digest(REFERENCE))
        self.assertEqual(self.data["synthesis"], SYNTH)
        self.assertEqual(set(self.rows), {label(*x) for x in plans()})
        for w, variant, bad in plans():
            key = label(w, variant, bad)
            with self.subTest(case=key), TemporaryDirectory() as tmp:
                case = samples(w)
                _, sources, fault = load(Path(tmp), None, case, variant, bad, rc1=True)
                row = self.rows[key]
                self.assertEqual(row["samples"], len(case.vectors))
                self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
                self.assertEqual(row["sources"], sources)
                self.assertEqual(row["first_difference"], list(fault) if fault else None)
                self.assertEqual(row["interpreter"], "detected" if bad else "passed")
                self.assertEqual(set(row["outputs"]), set(FORMATS))
                for cost in row["outputs"].values():
                    self.assertEqual(cost["depth"], max(cost["pins"].values()))
                    self.assertEqual(cost["combinational"], sum(cost["kinds"].values()))
                    self.assertEqual(cost["flops"], 0)
                    for phase in ("raw", "mapped"):
                        self.assertEqual(cost[phase], "witness" if bad else "proved")
        for refusal in ("tree", "prefix"):
            self.assertIn("E_CONSTRAINT", self.data["refusals"][refusal])

    def test_tradeoffs(self):
        for w in WIDTHS:
            for fmt in FORMATS:
                old, prefix, tree = [self.rows[label(w, name, False)]["outputs"][fmt]
                                     for name in ("original", "prefix", "tree")]
                if w == 1:
                    self.assertEqual([m["depth"] for m in (old, prefix, tree)], [3]*3)
                    continue
                self.assertLess(tree["depth"], old["depth"])
                self.assertLess(tree["combinational"], old["combinational"])
                self.assertLess(prefix["depth"], old["depth"])
                if fmt == "gates" and w >= 32:
                    self.assertGreater(prefix["combinational"], old["combinational"])
        saved = self.rows["original/65"]["outputs"]
        self.assertEqual([saved[x]["depth"] for x in ("sv", "v", "rtlil", "gates")], [33, 33, 33, 75])
