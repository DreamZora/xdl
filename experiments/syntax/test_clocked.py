import unittest

from .frontend import compile_source
from .verify_rtl import ROOT


class ClockedTests(unittest.TestCase):
    source = (ROOT / "examples/blink/clocked.xdl").read_text()

    def test_implicit_hold_reads_old_value(self):
        d = compile_source(self.source)
        self.assertEqual(d.variant, "clocked")
        self.assertEqual(d.updates["lit"].sv, "(tick ? (!lit) : lit)")

    def test_invalid_paths(self):
        for before, after, code in (
            ("lit <- !lit", "lit <- 0 lit <- 1", "E_DUP"),
            ("lit <- !lit", "", "E_MISSING"),
            ("comb {", "lit <- 1 comb {", "E_DUP"),
            ("led = lit", "if tick { led = lit }", "E_LATCH"),
            ("if tick", "if count", "E_TYPE"),
        ):
            with self.subTest(after=after), self.assertRaisesRegex(ValueError, code):
                compile_source(self.source.replace(before, after))
