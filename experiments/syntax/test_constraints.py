import unittest

from .frontend import compile_source


class ConstraintTests(unittest.TestCase):
    source = """module Gate[W: pos = 8, X: pos = W * 2](in a: uint[W], out y: uint[W])
    where W <= 16
    where X == W * 2
    { drive y = a }"""

    def test_elaboration(self):
        design = compile_source(self.source, {"W": 16})
        self.assertEqual(design.params, {"W": 16, "X": 32})
        self.assertEqual([c.text for c in design.constraints], ["W <= 16", "X == W * 2"])
        self.assertEqual(design.constraints[1].at, ("where", 3, 5))
        plain = self.source.replace("where W <= 16", "").replace("where X == W * 2", "")
        self.assertEqual(design.rtl(), compile_source(plain, {"W": 16}).rtl())

    def test_failing_clause(self):
        with self.assertRaisesRegex(ValueError, r"2:5: E_CONSTRAINT: W <= 16 failed \(17 <= 16\)"):
            compile_source(self.source, {"W": 17})
        with self.assertRaisesRegex(ValueError, r"3:5: E_CONSTRAINT: X == W \* 2 failed \(15 == 16\)"):
            compile_source(self.source, {"X": 15})

    def test_constant_operations(self):
        text = self.source.replace("where W <= 16", """
            where W != 0 where bits(W - 1) < 4
            where X >= W + 4 * 2 where exact_div(X, 2) > (W - 1)
        """)
        self.assertEqual(len(compile_source(text).constraints), 5)

    def test_only_one_comparison_of_naturals(self):
        for clause in ("a == 0", "bits(a) < 5", "(W < X) == 1", "1 <= W <= 16",
                       "W == X ? W : X", "W = 8", "W", "X > exact_div(W, 3)", "W < 1 - 2"):
            with self.subTest(clause=clause), self.assertRaisesRegex(ValueError, "2:5: E_CONSTRAINT"):
                compile_source(self.source.replace("W <= 16", clause))
