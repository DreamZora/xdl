import unittest

from .frontend import compile_source
from ..example_history import ROOT


class ClockedTests(unittest.TestCase):
    source = (ROOT / "examples/blink/clocked.xdl").read_text()

    def test_implicit_hold_reads_old_value(self):
        d = compile_source(self.source)
        self.assertEqual(d.variant, "clocked")
        update = d.updates["lit"]
        self.assertEqual(update.op, "mux")
        cond, changed, held = update.args
        self.assertEqual((cond.op, cond.value), ("ref", "tick"))
        self.assertEqual((changed.op, changed.args[0].value), ("!", "lit"))
        self.assertEqual((held.op, held.value), ("ref", "lit"))
        self.assertIn("lit <= (tick ? (!lit) : lit);", d.rtl())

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
