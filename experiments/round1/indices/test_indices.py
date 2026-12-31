import unittest

from . import probe
from .compare import compare, locate
from .layout import Index, View, pack


class Indices(unittest.TestCase):
    def test_current_xumi(self):
        observed = compare()
        self.assertEqual(observed["ApbIrq.configurations"], 32)
        self.assertEqual(len(observed), 13)

    def test_source_drift(self):
        with self.assertRaisesRegex(ValueError, "line4"):
            locate("IrqBank", "line3", "line4")

    def test_shape(self):
        for dim in (0, -1, True, "hardware"):
            with self.assertRaisesRegex(ValueError, "constant"):
                View("p", (2, dim), 5, "lsb")
        view = View("p", (2, 3), 5, "lsb")
        self.assertEqual(view.at(1, 2), "slice(p, 29, 25)")
        self.assertEqual(View("p", (2, 3), 5, "msb").at(1, 2), "slice(p, 4, 0)")
        with self.assertRaisesRegex(ValueError, "rank"):
            view.at(5)
        for i in (-1, 3, True, "sel"):
            with self.assertRaisesRegex(ValueError, "p axis 1: expected static 0..2"):
                view.at(0, i)
        with self.assertRaisesRegex(ValueError, "empty"):
            pack([])

    def test_columns(self):
        rows = list(probe.vectors("dynamic"))
        self.assertEqual(rows, list(probe.vectors("tree")))
        self.assertEqual(len(rows), 121)
        self.assertEqual(sum(q["q"] != 0 for _, q, _ in rows), 30)
        for pins, q, _ in rows[1:]:
            if pins["sel"] == 3:
                self.assertEqual(q["q"], 0)

    def test_sparse(self):
        idx = Index("sel", 2)
        entries = ["a", "b", "c"]
        with self.assertRaisesRegex(ValueError, "fallback"):
            idx.chain(entries)
        with self.assertRaisesRegex(ValueError, "4 leaves"):
            idx.tree("read", entries)
        with self.assertRaisesRegex(ValueError, "do not fit"):
            Index("sel", 1).chain(entries)
        self.assertEqual(idx.chain(entries, default="0"),
                         ["sel == 0 ? a :", "sel == 1 ? b :", "sel == 2 ? c :", "0"])
