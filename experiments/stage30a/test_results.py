"""Offline checks for the archived controls and bounds of the conclusions."""

import json
from unittest import TestCase

from ..stage26dsp.cases import corpus, fault_edit
from .__main__ import inputs
from .circuits import CASES, FULL, HERE, PRIOR
from .net import TARGETS
from .units import WIDTHS, completions, patterns


class FirStudy(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE / "results.json").read_text())
        cls.cases = cls.report["fir"]["cases"]

    def test_identity(self):
        self.assertEqual(inputs(), self.report["sources"])
        self.assertEqual(self.report["f1"]["checked"], 16)
        prior = json.loads((PRIOR.parent / "results.json").read_text())["fir"]
        for tag, name in (("old", "original"), ("MERN", "migrated")):
            for t in TARGETS:
                row = self.cases[tag][t]
                history = prior[name]["hardware"][t]
                self.assertEqual(row["sha256"], history["sha256"])
                for k in ("cells", "flops"):
                    self.assertEqual(row["legacy"][k], history[k])

    def test_disjoint_counts_and_replay(self):
        data = corpus("fir")
        self.assertEqual(data.details, self.report["fir"]["inputs"])
        expected = fault_edit(data, "zero_extend", True)[-1]
        self.assertEqual(set(self.cases), set(CASES))
        for tag, results in self.cases.items():
            self.assertEqual(set(results), set(TARGETS))
            for t, r in results.items():
                self.assertEqual(sum(r["kinds"].values()), r["cells"])
                self.assertEqual(r["flops"], 52)
                self.assertEqual(len(r["taps"]), 5)
                self.assertEqual(sum(r["taps"]) + r["quant"] + r["other"] + 52, r["cells"])
                if tag in FULL:
                    self.assertEqual(r["replayed"], len(data.rows))
                if tag == "wired":
                    self.assertEqual(tuple(r["fault"]), expected)
                    self.assertLessEqual(r["cells"], self.cases["double"][t]["cells"])
        for t, delta, depth in zip(TARGETS, (-16, 11, -13, -6), (1, 1, 0, 0), strict=True):
            old, new, trial = (self.cases[tag][t] for tag in FULL)
            self.assertEqual(new["cells"] - old["cells"], delta)
            self.assertEqual(trial["levels"] - new["levels"], depth)

    def test_v_factorial(self):
        for tag in CASES[1:-2]:
            row = self.cases[tag]["v"]
            self.assertEqual(row["taps"], [255, 276, 120, 295 if "R" in tag else 280, 41])
            self.assertEqual(row["quant"], 80 - 2 * (("R" in tag) + ("N" in tag)))
            self.assertEqual(row["other"], 372)
        before, after = (self.cases[tag]["v"]["trace"] for tag in ("old", "MERN"))
        self.assertEqual(before["pre"], after["pre"])
        self.assertEqual(before["techmap"]["kinds"], after["techmap"]["kinds"])
        self.assertNotEqual(before["techmap"]["sha256"], after["techmap"]["sha256"])
        for tap, counts in ((before, [7, 1271, 300, 280]), (after, [7, 1271, 322, 295])):
            self.assertEqual([tap[k]["cells"] for k in ("pre", "techmap", "fold", "merge")], counts)
            self.assertEqual(tap["merge"], tap["end"])

    def test_cross_width(self):
        units = self.report["units"]
        self.assertEqual(set(units), set(map(str, WIDTHS)))
        for w in WIDTHS:
            known, answers, partial = patterns(w)
            rows = units[str(w)]
            self.assertEqual(set(rows), set(TARGETS))
            self.assertRegex(rows["sv"]["proof"], r"[1-9][0-9]* are proven and 0 are unproven")
            self.assertEqual(len(known), len(answers))
            for t, row in rows.items():
                self.assertEqual((row["known"], row["partial"]), (len(known), len(partial)))
                for key in ("double", "wired"):
                    self.assertEqual(row[key]["flops"], 0)
                saving = row["double"]["cells"] - row["wired"]["cells"]
                self.assertEqual(saving, 0 if t == "gates" else 20)
                for phase, diff in row["differences"].items():
                    if phase == "interpreter":
                        self.assertEqual(diff["count"], 0)
                    if diff["count"] == 0:
                        self.assertIsNone(diff["first"])
                        continue
                    text, old, new = diff["first"]
                    self.assertIn(text, partial)
                    self.assertNotEqual(old, new)
                    for expected in completions(text, w):
                        for val in (old, new):
                            self.assertTrue(all(x in "xz" or x == y
                                                for x, y in zip(val, expected, strict=True)))
        self.assertEqual(units["8"]["sv"]["differences"]["mapped"]["count"], 5)
        self.assertEqual(units["8"]["gates"]["differences"]["raw"]["count"], 8)
