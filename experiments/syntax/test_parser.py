import unittest

from .parser import Parser, tokenize


class ParserTests(unittest.TestCase):
    def test_constants(self):
        source = """module Divider[HZ: pos = 6](in clk: clock, in rst: bit) {
            const HALF = exact_div(HZ, 2)
            sync rising(clk) reset high(rst) {
                reg phase: uint[bits(HALF - 1)] = 0
                let tick = phase == HALF - 1
        """
        for hz, width in [(2, 1), (6, 2), (50_000_000, 25)]:
            p = Parser(source)
            p.header({"HZ": hz})
            p.registers()
            p.bindings()
            self.assertEqual(p.reg_types["phase"], width)
            self.assertEqual(p.design.wires["tick"].kind, "bit")
        for params, code in [({"HZ": 0}, "E_PARAM"), ({"HZ": 3}, "E_DIV"),
                             ({"TYPO": 4}, "E_PARAM")]:
            with self.assertRaisesRegex(ValueError, code):
                Parser(source).header(params)

    def test_location_and_numeric_separator(self):
        token = tokenize("// advance\n    50_000")[0]
        self.assertEqual((token.line, token.column, int(token.text)), (2, 5, 50000))

    def test_phase_separation(self):
        for text, code in [("clk", "E_CLOCK"), ("x + 1", "E_CONST"),
                           ("x +% 1", "E_TYPE"), ("y", "E_NAME")]:
            p = Parser("module M(in clk: clock, in x: bit, out y: bit) { let w = " + text)
            p.header({})
            with self.assertRaisesRegex(ValueError, code):
                p.bindings()
