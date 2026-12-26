import unittest

from . import Signed, check, fragments


class Views(unittest.TestCase):
    def test_reconstruct(self):
        self.assertEqual(check(fragments()), {
            "rv32/Alu32": 11, "mac/Mul8": 2, "tiny_tpu/Pe": 2,
            "dsp/Fir5": 10, "dsp/FixedPipe": 2, "dsp/CordicShift": 8})

    def test_extensions(self):
        s = Signed("x", 4)
        self.assertEqual(s.extend(5, "y"), ([], "let y = cat(bit_at(x, 3), x)"))
        self.assertEqual(s.extend(6, "y", "b"),
                         (["let b = bit_at(x, 3)"], "let y = cat(cat(b, b), x)"))
        for target in (2, 4, 9, "wire", 5.0):
            with self.assertRaisesRegex(ValueError, "x: expected integer 5..8"):
                s.extend(target, "bad")

    def test_bounds_and_reinterpretation(self):
        for width in (True, 1, 65):
            with self.assertRaises(ValueError):
                Signed("x", width)
        s = Signed("x", 5)
        for operand in ("y", Signed("y", 6)):
            with self.assertRaisesRegex(ValueError, r"expected signed\[5\]"):
                s.less(operand)
        self.assertEqual(s.less(Signed("y", 5)), "(x ^ 16) < (y ^ 16)")
        self.assertEqual(len(s.right("amt", 2)[1]), 2)
        with self.assertRaisesRegex(ValueError, "amt: expected integer 1..2"):
            s.right("amt", 3)

    def test_first_bad_binding(self):
        with self.assertRaisesRegex(ValueError, "rv32/Alu32.xdl:4:1: expected"):
            check([("rv32/Alu32", 4, ["let signed_lt = a < b"])])
