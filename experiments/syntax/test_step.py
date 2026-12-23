import unittest

from .frontend import compile_source
from .verify_rtl import ROOT


class StepTests(unittest.TestCase):
    source = (ROOT / "examples/blink/step.xdl").read_text()

    def test_order_and_atomicity(self):
        design = compile_source(self.source)
        self.assertEqual(design.variant, "step")
        self.assertEqual(list(design.updates), ["count", "lit"])
        self.assertEqual(design.updates["lit"].sv, "(tick ? (!lit) : lit)")

    def test_invalid_tuples(self):
        for before, after, code in (
            ("(0, 0)", "(0)", "E_ARITY"),
            ("(0, !lit)", "(0)", "E_ARITY"),
            ("(0, !lit)", "(!lit, 0)", "E_TYPE"),
            ("emit (lit)", "emit (lit, lit)", "E_ARITY"),
            ("tick ?", "count ?", "E_TYPE"),
        ):
            with self.subTest(after=after), self.assertRaisesRegex(ValueError, code):
                compile_source(self.source.replace(before, after))
