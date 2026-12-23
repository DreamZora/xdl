import unittest

from .values import Token, Wire, binary, builtin, fit


class ValueTests(unittest.TestCase):
    def test_addition_is_separate_from_connection(self):
        arg = Wire(8, "a")
        self.assertEqual(binary(Token("+%", 1, 1), arg, 1).kind, 8)
        wide = binary(Token("+&", 1, 1), arg, 1)
        self.assertEqual(wide.kind, 9)
        with self.assertRaisesRegex(ValueError, "E_TYPE"):
            fit(wide, 8, Token("=", 1, 8))

    def test_constants(self):
        bits = Token("bits", 1, 1)
        self.assertEqual([builtin(bits, [x]) for x in (0, 1, 2, 3, 4, 2**32)], [1, 1, 2, 2, 3, 33])
        for args in ([1, 0], [5, 2]):
            with self.assertRaisesRegex(ValueError, "E_DIV"):
                builtin(Token("exact_div", 1, 1), args)
        with self.assertRaisesRegex(ValueError, "E_RANGE"):
            fit(256, 8, bits)

    def test_slices(self):
        fn = Token("slice", 5, 2)
        self.assertEqual(builtin(fn, [Wire(8, "a"), 5, 3]).kind, 3)
        for hi, lo in ((8, 0), (2, 3)):
            with self.assertRaisesRegex(ValueError, "5:2: E_RANGE"):
                builtin(fn, [Wire(8, "a"), hi, lo])
