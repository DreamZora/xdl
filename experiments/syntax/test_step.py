import unittest

from .frontend import compile_source
from ..example_history import ROOT


class StepTests(unittest.TestCase):
    source = (ROOT / "examples/blink/step.xdl").read_text()

    def test_order_and_atomicity(self):
        design = compile_source(self.source)
        self.assertEqual(design.variant, "step")
        self.assertEqual(list(design.updates), ["count", "lit"])
        update = design.updates["lit"]
        self.assertEqual(update.op, "mux")
        cond, changed, held = update.args
        self.assertEqual((cond.op, cond.value), ("ref", "tick"))
        self.assertEqual((changed.op, changed.args[0].value), ("!", "lit"))
        self.assertEqual((held.op, held.value), ("ref", "lit"))
        self.assertIn("lit <= (tick ? (!lit) : lit);", design.rtl())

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
