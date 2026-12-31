import unittest

from .frontend import compile_source
from .verify_rtl import ROOT


class NextTests(unittest.TestCase):
    source = (ROOT / "examples/blink/next.xum").read_text()

    def test_blink(self):
        for n in (1, 2, 3, 4, 5, 25_000_000, 2**32 + 3):
            d = compile_source(self.source, {"CLK_HZ": 2 * n})
            self.assertEqual(d.variant, "next")
            self.assertEqual(d.initial["count"].kind, max(1, (n - 1).bit_length()))

    def test_backend_keywords(self):
        rtl = compile_source("module Test(in input: bit, out output: bit) { drive output = input }").rtl()
        self.assertIn(r"assign \output  = \input ;", rtl)

    def test_illegal_rates(self):
        for hz, rate in ((0, 1), (-1, 1), (3, 2), (4, 0), (10, 3)):
            with self.assertRaisesRegex(ValueError, "E_PARAM|E_DIV"):
                compile_source(self.source, {"CLK_HZ": hz, "BLINK_HZ": rate})

    def test_invalid_edits(self):
        update = "next lit = tick ? !lit : lit"
        for before, after, code in [
            (update, "", "E_MISSING"),
            (update, update + " next lit = 1", "E_DUP"),
            ("drive led = lit", "drive led = count", "E_TYPE"),
            ("count +% 1", "count +& 1", "E_TYPE"),
            ("drive led", "drive unknown", "E_TARGET"),
            ("drive led = lit", "drive led = 2", "E_RANGE"),
        ]:
            with self.subTest(after=after), self.assertRaisesRegex(ValueError, code):
                compile_source(self.source.replace(before, after))
