"""Offline checks for changed sources, stale output and lost fault coverage."""
import json
import unittest
from unittest.mock import patch

from experiments.evidence import snapshot
from experiments.stage91.composition.frozen import FIXTURE, REG, STAGE, TOP
from .. import wrappers
from . import SIZES, VARIANTS, expected
from .__main__ import REPORT, fingerprint, summary


class Wrappers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(REPORT.read_text())

    def test_declarations_and_layout_edits(self):
        self.assertEqual(self.data.keys(), VARIANTS.keys())
        revision = "b8addb2fd710b91fba1f155980aa7ab2cb1dea6edb53bb42cefc94757ea26739"
        inputs = "experiments/stage92/wrappers"
        with snapshot(revision, inputs) as tree:
            variants = {"manual": (), "fields": (STAGE, REG), "merged": (STAGE, TOP)}
            with patch.multiple(wrappers, HERE=tree / inputs, FIXTURE=FIXTURE, TOP=TOP, VARIANTS=variants):
                archived = {form: summary(form) for form in variants}
        for form, record in self.data.items():
            files = record["files"]
            self.assertEqual(files, archived[form])
            current = summary(form)
            for key in ("word", "link", "choose", "files"):
                self.assertEqual(current[key], files[key])
            self.assertEqual(files["word"], 2 if form == "manual" else 1)
            self.assertEqual(files["link"], 1 if form == "merged" else 2)
            self.assertEqual(files["choose"], 1)
            self.assertEqual(set(record["sizes"]), {f"{n}x{w}" for n, w in SIZES})
            for row in record["sizes"].values():
                layout = row["layout"]
                self.assertEqual(layout["files"], {
                    "manual": [STAGE, REG], "merged": [STAGE], "fields": [REG]
                }[form])
                self.assertEqual(layout["cost"], row["cost"])
                self.assertEqual("one_sided" in layout, form == "manual")

    def test_pins_state_and_first_fault(self):
        for n, w in SIZES:
            original = self.data["manual"]["sizes"][f"{n}x{w}"]
            correct = list(expected(n, w))[:-1]
            bad = next((a, b) for a, b in zip(expected(n, w, True), correct) if a != b)
            for form in VARIANTS:
                row = self.data[form]["sizes"][f"{n}x{w}"]
                self.assertEqual(row["signature"], original["signature"])
                self.assertEqual(row["trace"], fingerprint(correct))
                self.assertEqual(row["miswire"], dict(sample=bad[0]["sample"],
                                 actual=bad[0]["after"]["mirror_data"],
                                 expected=bad[1]["after"]["mirror_data"]))
                self.assertEqual(row["definitions"], 3 if form == "merged" else 5)
                self.assertEqual(row["paths"], 1+(n+1)*(1 if form == "merged" else 2))
                self.assertEqual(row["state_bits"], n*(w+1) + w+2)
                self.assertEqual(row["cost"], dict(flops=n*(w+1), combinational=0, depth=0))

    def test_saved_and_public_names(self):
        for form in VARIANTS:
            row = self.data[form]["sizes"]["3x3"]
            self.assertEqual(row["second_word"], "1101")
            self.assertEqual(row["layout"]["second_word"], "1011")
            mapping = row["mapping"]
            self.assertEqual(mapping["saved"], "u$gen$0.saved" if form == "merged"
                             else "u$gen$0.bank.saved")
            for name in ("bank.q", "r"):
                self.assertEqual(name in mapping["stage_signals"], form == "manual")
            for name in ("mirror.r", "mirror.saved"):
                self.assertIn("E_NAME", row["unreadable"][name])
            if form == "fields":
                self.assertIn("E_PORT", row["old_caller"])
                self.assertIn("E_NAME", row["unreadable"]["bank.q"])
            if form == "merged":
                self.assertIn("E_NAME", row["old_caller"])
