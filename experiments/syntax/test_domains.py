import unittest

from .frontend import compile_source
from .verify_rtl import ROOT


class DomainTests(unittest.TestCase):
    source = (ROOT / "examples/clocks/phases.xdl").read_text()

    def reject(self, text, code):
        with self.assertRaisesRegex(ValueError, code):
            compile_source(text)

    def test_two_edges_two_states(self):
        d = compile_source(self.source)
        self.assertEqual(d.owners["first"], "up")
        self.assertEqual(d.owners["second"], "down")
        self.assertEqual(d.domains["down"].edge, "falling")
        self.assertEqual(d.initial, {})

    def test_invalid_controls(self):
        for old, new, code in [
            ("rising(clk)", "rising(a)", "E_CLOCK"),
            ("first = a", "first = clk", "E_CLOCK"),
            ("first: bit", "first: bit = 0", "E_RESET"),
            ("sync down", "sync up", "E_DOMAIN"),
            ("a: bit @up", "a: bit", "E_DOMAIN"),
            ("b_q: bit @down", "b_q: bit @wrong", "E_DOMAIN"),
            ("next second", "next first", "E_CDC"),
            ("drive b_q", "drive a_q", "E_CDC"),
        ]:
            with self.subTest(new=new):
                self.reject(self.source.replace(old, new), code)

    def test_cannot_hide_crossing(self):
        source = self.source.replace("next first", "let alias = !first next first")
        for expr in ("first", "a", "alias", "!alias", "b & alias", "alias ? 1 : 0",
                     "bit_at(cat(b, alias), 0)", "slice(cat(alias, b), 0, 0) == 0"):
            with self.subTest(expr=expr):
                self.reject(source.replace("second = b", "second = " + expr),
                            "E_CDC.*belongs to up, accessed from down")

    def test_reset_is_control(self):
        source = self.source.replace("in clk:", "in rst: reset, in clk:")
        source = source.replace("reset none", "reset sync low(rst)", 1)
        source = source.replace("reg first: bit", "reg first: bit = 0")
        self.assertFalse(compile_source(source).domains["up"].active_high)
        self.reject(source.replace("first = a", "first = rst"), "E_RESET")
        self.reject(source.replace("reset none", "reset sync low(rst)"), "E_RESET")
