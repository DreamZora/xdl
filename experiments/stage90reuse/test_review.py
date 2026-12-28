"""Detect off-by-one edits, lost errors, false reuse and unstable performance."""
from collections import Counter
import unittest

from . import HERE, MODES, ROUNDS, STEPS, digest, schedule
from .review import read, review

ARCHIVE = HERE / "rc2"


class Reuse(unittest.TestCase):
    def setUp(self):
        self.windows = read(ARCHIVE)
        self.first, self.second = self.windows

    def test_complete_archive(self):
        self.assertEqual([digest(ARCHIVE / f"window{i}.json.gz") for i in (1, 2)],
                         ["423338440fa83521820d27ecdf244d120e58ca4811a33b04d1d4444d013f64fa",
                          "6849b95f4101d2031d928400cccf9a4c2a920c19620e21b3d11bf04687c430ab"])
        report = review(self.windows)
        for w in report["windows"]:
            self.assertEqual({k: v["starts"] for k, v in w["usage"].items()},
                             dict(A=1833, R=1833, S=407, P=1))
        self.assertEqual(report["stops"], dict(snapshot=[], persistent=[]))
        for w in report["windows"]:
            for case in w["comparisons"].values():
                for edit in case["edits"].values():
                    self.assertEqual(edit["faster"], 101)
                    self.assertLess(edit["noise"], 1.008)

    def test_balanced(self):
        for i in (0, 1):
            rows = list(schedule(i))
            for position in range(4):
                slot = rows[position::4]
                self.assertEqual(Counter(k for k, _ in slot), {k: ROUNDS for k in MODES})
                for step in STEPS:
                    counts = Counter(k for k, s in slot if s == step)
                    self.assertEqual(sorted(counts.values()), [25, 25, 25, 26])

    def test_swapped_editor(self):
        self.second["inputs"]["editor"]["session.py"] = "changed"
        with self.assertRaisesRegex(ValueError, "changed inputs"):
            review(self.windows)

    def test_wrong_compiler(self):
        self.first["program"] = "older"
        with self.assertRaisesRegex(ValueError, "program"):
            review(self.windows)

    def test_missing_repair(self):
        self.first["samples"].pop()
        with self.assertRaisesRegex(ValueError, "missing or reordered"):
            review(self.windows)

    def test_reordered(self):
        rows = self.first["samples"]
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaisesRegex(ValueError, "missing or reordered"):
            review(self.windows)

    def test_short_timing(self):
        row = self.second["samples"][100]
        row[-1] = row[-2] - 1
        with self.assertRaisesRegex(ValueError, "time boundary"):
            review(self.windows)

    def test_missing_diagnostic(self):
        self.first["sessions"]["A"]["diagnostics"] = "empty"
        with self.assertRaisesRegex(ValueError, "diagnostics"):
            review(self.windows)

    def test_replaced_child(self):
        self.second["sessions"]["P"]["events"][103][1] += 1
        with self.assertRaisesRegex(ValueError, "child lifetime"):
            review(self.windows)

    def test_unreported_restart(self):
        self.first["sessions"]["S"]["events"][20][0] += "+-"
        with self.assertRaisesRegex(ValueError, "child lifetime"):
            review(self.windows)

    def test_missed_exit_error(self):
        self.first["sessions"]["P"]["memory"]["kib_exit"][0][1] = 0
        with self.assertRaisesRegex(ValueError, "child exit"):
            review(self.windows)

    def test_decision(self):
        for w in self.windows:
            for service in w["sessions"].values():
                service["editor_kib"] = 25000
                for child in service["memory"]["kib_exit"]:
                    child[0] = 4100
            for row in w["samples"]:
                row[2:] = [10, 20, 100 if row[0] in "AR" else 75]
        self.assertEqual(review(self.windows)["stops"], dict(snapshot=[], persistent=[]))
        for w in self.windows:
            w["sessions"]["P"]["editor_kib"] *= 2
            for row in w["samples"]:
                label, step = row[:2]
                if step == "leaf_error" and label == "S":
                    row[-1] = 115
                if step == "image_error" and label == "R":
                    row[-1] = 111
        stops = review(self.windows)["stops"]
        self.assertIn("memory.editor", stops["persistent"])
        self.assertIn("memory.sum", stops["persistent"])
        self.assertIn("leaf_error.regression", stops["snapshot"])
        self.assertIn("leaf_error.tail", stops["snapshot"])
        for reasons in stops.values():
            self.assertIn("image_error.noisy", reasons)
