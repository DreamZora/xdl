import unittest

from .ir import Expr, Token
from .values import Integer, binary, builtin, fit


class ValueTests(unittest.TestCase):
    def test_addition_is_separate_from_connection(self):
        arg = Expr("ref", 8, Token("a", 1, 1), value="a")
        one = Integer(1, Token("1", 1, 6))
        self.assertEqual(binary(Token("+%", 1, 1), arg, one).kind, 8)
        wide = binary(Token("+&", 1, 1), arg, one)
        self.assertEqual(wide.kind, 9)
        with self.assertRaisesRegex(ValueError, "E_TYPE"):
            fit(wide, 8, Token("=", 1, 8))

    def test_constants(self):
        bits = Token("bits", 1, 1)
        values = [builtin(bits, [Integer(x, bits)]).value for x in (0, 1, 2, 3, 4, 2**32)]
        self.assertEqual(values, [1, 1, 2, 2, 3, 33])
        for args in ([1, 0], [5, 2]):
            with self.assertRaisesRegex(ValueError, "E_DIV"):
                builtin(Token("exact_div", 1, 1), [Integer(x, bits) for x in args])
        with self.assertRaisesRegex(ValueError, "E_RANGE"):
            fit(Integer(256, bits), 8, bits)

    def test_division_modes_do_not_round_through_float(self):
        for a, b in [(0, 7), (1, 9), (10, 2), (2**129 + 1, 2), (2**130, 2**65)]:
            for op, expected in (("$floor_div", a // b), ("$ceil_div", (a + b - 1) // b)):
                at = Token(op, 1, 5)
                result = builtin(at, [Integer(a, at), Integer(b, at)])
                self.assertEqual(result, Integer(expected, at))
        for op in ("$floor_div", "$ceil_div"):
            at = Token(op, 3, 5)
            with self.assertRaisesRegex(ValueError, "3:5: E_DIV"):
                builtin(at, [Integer(7, at), Integer(0, at)])
        at = Token("/", 3, 7)
        for b in (0, 2):
            with self.assertRaisesRegex(ValueError, "3:7: E_DIV"):
                binary(at, Integer(7, at), Integer(b, at))

    def test_slices(self):
        fn = Token("slice", 5, 2)
        arg = Expr("ref", 8, fn, value="a")
        result = builtin(fn, [arg, Integer(5, fn), Integer(3, fn)])
        self.assertEqual((result.op, result.kind, result.value), ("slice", 3, 3))
        for hi, lo in ((8, 0), (2, 3)):
            with self.assertRaisesRegex(ValueError, "5:2: E_RANGE"):
                builtin(fn, [arg, Integer(hi, fn), Integer(lo, fn)])
