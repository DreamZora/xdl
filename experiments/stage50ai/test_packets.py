"""Check packet isolation, paired initial code, exact signs and fault coverage offline."""
import unittest
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from . import FILES, TASKS, WIDTHS, material, prepare
from .oracle import corrupt, expected, signed, vectors


class Packets(unittest.TestCase):
    def test_isolation(self):
        with TemporaryDirectory() as directory:
            for task in TASKS:
                p = Path(directory)/task
                prepare(task, p)
                self.assertEqual({item.name for item in p.iterdir()}, {"TASK.txt", FILES[task[0]]})
                with self.assertRaises(FileExistsError):
                    prepare(task, p)
        for kind, filename in FILES.items():
            library = material(kind+"-library")[filename].removeprefix("import std.product as P\n")
            native = material(kind+"-native")[filename]
            self.assertEqual(library.split("\n\n")[::2], native.split("\n\n")[::2])
            self.assertNotEqual(library, native)

    def test_extremes_and_sign(self):
        for w, s in product(range(1, 9), repeat=2):
            for raw in range(1 << w):
                self.assertEqual(signed(raw, w), (raw ^ (1 << (w-1))) - (1 << (w-1)))
            p = dict(valid=1, reading=1 << (w-1), baseline=(1 << (w-1))-1,
                     gain=1 << (s-1), rst=0, tag=3, reverse=0)
            _, pos, neg = expected("b", (w, s), [p, p | dict(reverse=1), p])
            full = ((1 << w)-1)*(1 << (s-1))
            self.assertEqual(pos["data_out"], full)
            self.assertEqual(neg["data_out"], (1 << (w+s+1))-full)

    def test_input_faults(self):
        for kind, width in product("ab", WIDTHS):
            rows, counts = vectors(kind, width)
            self.assertGreater(counts["directed"], 0)
            faults = list(corrupt(kind, width, rows))
            self.assertEqual(len(faults), 3 if kind == "a" else 4)
            for _, bad, first in faults:
                self.assertTrue(1 < first <= len(rows))
                self.assertEqual([r["expect"] for r in bad], [r["expect"] for r in rows])
