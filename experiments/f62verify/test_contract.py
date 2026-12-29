"""No compiler invocation or timing in these checks."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..release_perf import BASE, PINNED
from ..stage72 import encode
from ..stage87mixed.report import verify_samples
from . import SEVEN, VERSION, comparisons, identities, original
from .report import compare, result, review


class Contract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = original()
        cls.release = result(cls.data, PINNED)

    def test_recompute_100(self):
        report = self.release
        self.assertEqual(set(report["p95"]), set(SEVEN))
        self.assertEqual(report["peaks"], [])
        self.assertFalse(report["no_detected_regression"])
        self.assertFalse(report["all_long_faster_without_risk"])
        for key, expected in zip(SEVEN, (4147, 2155, 5811, 5320, 32711, 4689, 20649), strict=True):
            self.assertEqual(report["points"][key]["wall_p95_ns"]["delta"], expected)
        self.assertIn(("event", "again", "cpu"), report["repeated"])
        self.assertIn(("event", "again", "wall"), report["repeated"])

    def test_tail_and_peak_use_separate_guards(self):
        rows = [deepcopy(row) for row in self.data["samples"] if row["cpu"] == 10]
        for row in rows:
            value = row["timings"]["cold"]
            value["wall"] = 105 if row["label"] == "fast" else 100
            value["peak_kib"] = 211 if row["label"] == "fast" else 200
        point = comparisons(rows, (10,))["10.alu.cold"]
        self.assertFalse(point["p95_risk"])
        self.assertTrue(point["peak_risk"])
        self.assertEqual(point["wall_p95_ns"]["pct"], 5)

    def test_count_new_locations_even_if_original_seven_clear(self):
        current = dict(self.release, p95=["10.alu.error"])
        delta = compare(self.release, current)
        self.assertEqual(delta["no_longer_exceeded"], list(SEVEN))
        self.assertEqual(delta["new"], ["10.alu.error"])
        self.assertFalse(delta["recurring"])

    def test_screen_or_different_build_cannot_authenticate(self):
        for bad in (BASE, PINNED["fast"], PINNED["llvm"], "0"*64, "x"*64):
            with self.subTest(bad), self.assertRaises(ValueError):
                identities(bad, "1"*64)
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "screen.json.gz").write_bytes(b"screen")
            with self.assertRaises(FileNotFoundError):
                review(root, "1"*64, "2"*64)
            (root / "controls.json.gz").write_bytes(b"control")
            (root / "mixed.json.gz").write_bytes(b"mixed")
            (root / "manifest.json").write_bytes(encode(dict(version=VERSION, programs=PINNED)))
            with self.assertRaisesRegex(ValueError, "replaced samples"):
                review(root, "1"*64, "2"*64)

    def test_cannot_omit_last_sample_or_replace_first_error(self):
        rows = self.data["samples"]
        with self.assertRaises(ValueError):
            verify_samples(dict(self.data, samples=rows[:-1]))
        changed = deepcopy(rows[0])
        timings = changed["timings"]
        timings["error"]["response"] = timings["repair"]["response"]
        with self.assertRaisesRegex(ValueError, "reply differs"):
            verify_samples(dict(self.data, samples=[changed, *rows[1:]]))
