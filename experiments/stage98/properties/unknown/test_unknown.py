"""A simulator X is evidence, never a wildcard or a replacement for an assertion."""

import json
import unittest

from experiments.stage92.maskedit.test_maskedit import optimistic_hold
from . import ARCHIVE, vectors
from .__main__ import measure
from .widths import REPORT


class Unknown(unittest.TestCase):
    def test_known_bit_flip(self):
        with self.assertRaises(ValueError):
            measure([({}, {"word": "1x"})], [{"word": "00"}])
        delta = measure([({}, {"word": "1x"})], [{"word": "x0"}])
        self.assertEqual(delta["events"], 1)
        self.assertEqual(delta["bit_errors"], dict(lost=1, invented=1))

    def test_origin_of_enable_difference(self):
        data = json.loads(ARCHIVE.read_text())["PatchRegister"]
        rows = vectors("PatchRegister")
        delta = measure(rows, list(optimistic_hold()))
        paths = data["per_format"]["differences"]
        self.assertEqual(paths["generic"], delta)
        self.assertEqual(paths["lut_mux"], delta)
        self.assertEqual(delta["pins"]["word"]["first"], 8)
        self.assertEqual(delta["pins"]["changed"]["first"], 46)
        self.assertEqual(set(paths["lut_dff"]["bit_errors"]), {"lost"})
        self.assertEqual(paths["lut_both"]["events"], 0)

    def test_lut_selection(self):
        data = json.loads(ARCHIVE.read_text())["Unit"]
        paths = data["per_format"]["differences"]
        self.assertEqual(paths["lut"], paths["lut_dff"])
        self.assertEqual(paths["lut_mux"]["events"], 0)
        self.assertEqual(paths["lut"]["pins"]["merged"]["first"], 3)
        sweep = json.loads(REPORT.read_text())
        widths = sweep["per_format"]
        self.assertEqual(data["formats"], sweep["formats"])
        self.assertEqual(widths["8"]["lost"], {
            k: v["events"] for k, v in paths["lut"]["pins"].items()})
        self.assertEqual(sum(v["samples"] for v in widths.values()), 28184)
        self.assertTrue(all(not v["replay_errors"] for v in widths.values()))
