import unittest

from . import behavioral, classify, consensus, pairs


class Products(unittest.TestCase):
    def test_signs_and_masks(self):
        self.assertEqual(consensus("111", "00100"), ("00011100", "11111100"))
        self.assertEqual(consensus("11x", "00100"), ("00011x00", "11111x00"))
        self.assertEqual(consensus("xxx", "00000"), ("0"*8, "0"*8))
        self.assertEqual(consensus("xxx", "xxx"), ("x"*6, "xxxxxx"))
        self.assertEqual(behavioral(("xxx", "00000"), ("0"*8, "0"*8)), ("x"*8, "x"*8))

    def test_classifier(self):
        cases = [("001", "0x1")]
        exact = [consensus(*cases[0])]
        self.assertEqual(exact, [("0000x1",)*2])
        for cause, word in [("false certainty", "000001"), ("wrong value", "0000x0"),
                            ("invalid product", "0000z1")]:
            with self.subTest(word=word), self.assertRaisesRegex(ValueError, cause):
                classify(cases, exact, [(word, word)])
        with self.assertRaises(ValueError):
            classify(cases, exact, [])
        with self.assertRaises(ValueError):
            classify(cases, exact, exact*2)
        with self.assertRaisesRegex(ValueError, "lost known product"):
            classify([("001", "001")], [("000001",)*2], [("xxxxxx",)*2])
        result = classify(cases, exact, [("xxxxxx", "0000x1")])
        self.assertEqual(result["unsigned"]["extra_x_bits"], 5)
        self.assertEqual(result["signed"]["behavior_differences"], 1)
        self.assertEqual(result["signed"]["extra_x_bits"], 0)

    def test_distinct_inputs(self):
        for b in (3, 5):
            cases = set(pairs(3, b))
            self.assertEqual(len(cases), 3**(3+b))
            self.assertEqual(sum("x" not in a+c for a, c in cases), 2**(3+b))
