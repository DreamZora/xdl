import unittest

from . import Write, lower, merge


class Lowering(unittest.TestCase):
    def test_rank_over_source_order(self):
        lo = Write(2, "load", 15, "data")
        hi = Write(9, "hold", 3, "q")
        code = lower("q", 4, hi, lo)
        self.assertEqual(code, lower("q", 4, lo, hi))
        self.assertEqual(code, "let q_step1 = (load) ? data : q\n        "
                         "next q = (hold) ? ((q_step1 & 12) | ((q) & (3))) : q_step1")

    def test_invalid_plan(self):
        w = Write(1, None, 1, "x")
        with self.assertRaisesRegex(ValueError, "q item 2"):
            lower("q", 1, w, w)
        for mask in (0, -1, 256, True, " "):
            with self.assertRaisesRegex(ValueError, "q rank 1"):
                lower("q", 8, Write(1, "valid", mask, "data"))
        with self.assertRaisesRegex(ValueError, "width"):
            lower("q", 0, w)
        with self.assertRaisesRegex(ValueError, "empty"):
            lower("q", 8)

    def test_ordinary_load(self):
        self.assertEqual(merge(8, "q", "load", 255, "value"), "(load) ? value : q")


class ProjectTrials(unittest.TestCase):
    def test_replacements(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from .cases import TRIALS
        from .check import prepare, replace_update, faults
        from ...stage5.runner import edit
        self.assertEqual(len(TRIALS), 5)
        for trial in TRIALS:
            with TemporaryDirectory() as tmp:
                spec, case = prepare(Path(tmp), trial)
                before = spec.SOURCES[0].read_text()
                text = replace_update(before, trial, trial.candidate())
                self.assertNotEqual(before, text)
                self.assertEqual(text, replace_update(before, trial, trial.library()))
                self.assertLess(text.rindex("        let "), text.index("        next "))
                for file, old, new, (n, phase, pin, want, got) in faults(trial, before).values():
                    self.assertEqual(file, spec.SOURCES[0].name)
                    self.assertNotEqual(edit(text, old, new), text)
                    self.assertEqual(case.vectors[n-1][1 if phase == "after" else 2][pin], want)
                    self.assertNotEqual(want, got)
