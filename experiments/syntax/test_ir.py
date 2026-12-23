import unittest

from .frontend import compile_source


class IRTests(unittest.TestCase):
    def test_long_chain(self):
        expression = " ^ ".join(["a"] * 1200)
        design = compile_source("module Chain(in a: bit, out b: bit) { drive b = " + expression + " }")
        self.assertEqual(design.rtl().count(" ^ "), 1199)
