"""Packet restrictions and independent cross-checks of the mathematics."""
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import FILES, TASKS, WIDTHS, material, prepare
from .grade import method
from .oracle import corrupt, decode, expected, vectors


class Packets(unittest.TestCase):
    def test_scope(self):
        for task in TASKS:
            with TemporaryDirectory() as folder:
                path = Path(folder)/"packet"
                prepare(task, path)
                self.assertEqual(set(p.name for p in path.iterdir()), {FILES[task[0]], "TASK.txt"})
                with self.assertRaises(FileExistsError):
                    prepare(task, path)
            text = material(task)[FILES[task[0]]]
            self.assertFalse(method(task, text.replace("reg ", "let ")))
            self.assertFalse(method(task, text.replace("drive ", "next ")))
        source = material("b-native")["Detect.xum"]
        self.assertFalse(method("b-native", source))
        trial = source.replace("Phase.One", "Phase.Prefix").replace("return x", "return x +% 1")
        self.assertTrue(method("b-native", trial))

    def test_decode(self):
        for w in WIDTHS:
            rows, _ = vectors("a", w)
            for row in rows:
                p = row["inputs"]
                prev, result = p["src_seed"], 0
                for i in range(4):
                    chunk = (p["src_data"] >> (w*i)) & ((1 << w)-1)
                    prev = chunk if p["src_heads"] & (1 << i) else chunk ^ prev
                    result |= prev << (w*i)
                self.assertEqual(decode(p, w), result)

    def test_overlapping(self):
        for w in WIDTHS:
            rows, hits = vectors("b", w)
            self.assertEqual(hits["doubles"], 5)
            phase = 0
            for row in rows:
                p = row["inputs"]
                report = 0
                if p["rst"]:
                    phase = 0
                elif p["valid"]:
                    hit = phase == 2 and p["symbol"]
                    phase = 1 if p["symbol"] else 2 if phase == 1 else 0
                    report = (hit << w) | ((p["value"]+hit) & ((1 << w)-1))
                self.assertEqual(report, row["expect"]["report"])

    def test_coverage(self):
        for k, w in product("ab", WIDTHS):
            rows, _ = vectors(k, w)
            self.assertEqual(len(rows), 388 if k == "a" else 578)
            self.assertNotEqual(expected(k, w, [r["inputs"] for r in rows], old=True), rows)
            faults = list(corrupt(k, w, rows))
            self.assertEqual(len(faults), 3)
            self.assertTrue(all(1 < num <= len(rows) for _, _, (num, phase) in faults))
