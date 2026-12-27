"""Offline verification of the original evidence and width-specific results."""
from hashlib import sha256
import json
import unittest

from ..stage7d.measure import digest
from ..stage13.cases import narrow
from . import BEFORE, CURRENT, HERE
from .__main__ import FORMATS, WIDTHS
from .levels import masks, patterns, reference


class TestNarrow(unittest.TestCase):
    def test_unknowns(self):
        # A missing interior bit must not hide two known, opposite signs.
        self.assertEqual(reference("0x10", 2), dict(low_bits="10", saturated="01", clipped="1"))
        self.assertEqual(reference("1z01", 2), dict(low_bits="01", saturated="10", clipped="1"))
        self.assertEqual(reference("x011", 3), dict(low_bits="011", saturated="xxx", clipped="x"))
        self.assertEqual(reference("0x01", 3), dict(low_bits="x01", saturated="xx1", clipped="x"))
        self.assertEqual(masks("0xz1"), dict(known=9, value=1))

    def test_known_saturation(self):
        for w, n in WIDTHS:
            for inputs, output in narrow(w, n).vectors:
                word = f"{inputs['data_in']:0{w}b}"
                self.assertEqual({k: int(v, 2) for k, v in reference(word, n).items()}, output)

    def test_levels(self):
        data = json.loads((HERE / "results.json").read_bytes())
        self.assertEqual(data["sources"], dict(before=digest(BEFORE), after=digest(CURRENT),
                                               probe=digest(HERE / "Probe.xdl")))
        self.assertEqual(data["rejected"], dict(input="0x10", clipped="1", adjacent="x"))
        self.assertEqual(len(data["cases"]), len(WIDTHS))
        for w, n in WIDTHS:
            with self.subTest(w=w, n=n):
                words = patterns(w)
                values = [" ".join(reference(word, n).values()) for word in words]
                case = narrow(w, n)
                row = data["cases"][case.key]
                self.assertEqual((row["levels"], row["known"]), (len(words), len(case.vectors)))
                for key, lines in (("inputs", words), ("expected", values)):
                    self.assertEqual(row[key], sha256(("\n".join(lines)+"\n").encode()).hexdigest())
                for arm in ("before", "after"):
                    self.assertEqual(row[arm]["orc"], "passed" if w <= 128 else "E_TARGET")
                    self.assertEqual(row[arm]["interpreter"], "passed")
                for target in FORMATS:
                    old = dict(row["before"][target])
                    self.assertEqual(old["flops"], 0)
                    if w == n + 1:
                        old["combinational"] -= 3
                        old["depth"] -= 2
                    self.assertEqual(row["after"][target], old)

    def test_migration(self):
        old = json.loads((HERE.parent / "stage17/results.json").read_bytes())
        new = json.loads((HERE / "current17.json").read_bytes())
        self.assertEqual(old["r8"], new["r8"])
        self.assertEqual(old["original"], new["original"])
        for name, earlier in old["trial"].items():
            current = new["trial"][name]
            self.assertEqual(earlier["pins"], current["pins"])
            if name not in ("Fft4", "Conv"):
                self.assertEqual(earlier, current)
                continue
            self.assertEqual(earlier["sources"]["XNarrow.xdl"], digest(BEFORE))
            self.assertEqual(current["sources"]["XNarrow.xdl"], digest(CURRENT))
            for target in FORMATS:
                a, b = (d["hardware"][target] for d in (earlier, current))
                self.assertEqual(a["flops"], b["flops"])
                self.assertEqual(a["cells"]-b["cells"], 48 if name == "Fft4" else 0)
                if name == "Fft4":
                    self.assertEqual(b["cells"], new["original"][name]["hardware"][target]["cells"])
