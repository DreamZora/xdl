import unittest

from .frontend import compile_source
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

    def test_compile_time_division(self):
        src = """module Sizes[N:pos=25, D:pos=$ceil_div(N, 8)](out q:uint[$bits(D)])
            where D == $floor_div(N + 7, 8) {
            const ratio = 36 / 3 / 2 * 3 // left associative
            drive q = ratio / (2 * 3)
        }"""
        design = compile_source(src)
        self.assertEqual(design.params, {"N": 25, "D": 4})
        self.assertEqual(design.outputs["q"], 3)
        self.assertEqual([(v.op, v.value) for v in design.nodes()], [("const", 3)])

    def test_builtin_names_are_not_reserved(self):
        src = """module M(in bits: bit, in exact_div: bit, out q: uint[bits(3)]) {
            const floor_div = $floor_div(7, 2)
            const ceil_div = $ceil_div(7, 2)
            drive q = bits & exact_div ? exact_div(ceil_div, 2) : floor_div
        }"""
        q = compile_source(src).drives["q"]
        self.assertEqual(q.width, 2)
        self.assertEqual([value.value for value in q.args[1:]], [2, 3])
        for expr, code in (("floor_div(7,2)", "E_CALL"), ("ceil_div(7,2)", "E_CALL"),
                           ("$ceil_div(1)", "E_CALL"), ("$bits", "E_SYNTAX"),
                           ("$ bits(3)", "E_SYNTAX"), ("$typo(1)", "E_CALL"),
                           ("bits / 1", "E_CONST"), ("$floor_div(1, bits)", "E_CONST")):
            with self.subTest(expr=expr), self.assertRaisesRegex(ValueError, code):
                compile_source(src.replace("$floor_div(7, 2)", expr))

    def test_phase_separation(self):
        for text, code in [("clk", "E_CLOCK"), ("x + 1", "E_CONST"),
                           ("x +% 1", "E_TYPE"), ("y", "E_NAME")]:
            p = Parser("module M(in clk: clock, in x: bit, out y: bit) { let w = " + text)
            p.header({})
            with self.assertRaisesRegex(ValueError, code):
                p.bindings()
