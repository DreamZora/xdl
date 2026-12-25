import unittest

from .oracle import cases, pack, trace, unpack


class OracleTest(unittest.TestCase):
    def test_lane_order_and_sign(self):
        for width in (8, 32):
            for bit in range(16 * width):
                word = 1 << bit
                matrix = list(unpack(word, width))
                pos, k = divmod(bit, width)
                self.assertEqual(matrix.pop(pos), (-1 if k == width - 1 else 1) << k)
                self.assertEqual(matrix, [0] * 15)
                self.assertEqual(pack(unpack(word, width), width), word)

    def test_limits(self):
        with self.assertRaises(ValueError):
            pack((128,) * 16, 8)
        with self.assertRaises(ValueError):
            unpack(1 << 512, 32)

    def test_observable_failures(self):
        by_key = {(s.case, s.cycle): s for s in trace()}
        final = by_key["negate", 15]
        self.assertEqual(final.c, tuple(range(-1, -17, -1)))
        self.assertEqual(by_key["max", 15].c, (65536,) * 16)
        self.assertEqual(by_key["min", 15].c, (-65024,) * 16)
        self.assertEqual(by_key["cancel", 15].c, (0,) * 16)
        before = by_key["negate", 14]
        self.assertEqual((before.done, before.c[-1]), (1, 0))
        with self.assertRaisesRegex(AssertionError, r"t=14 C\[3\]\[3\]"):
            before.check(1, final.c)
        with self.assertRaisesRegex(AssertionError, r"t=15 C\[3\]\[3\]"):
            final.check(0, before.c)
        with self.assertRaisesRegex(AssertionError, "t=15 done"):
            final.check(1, final.c)
        with self.assertRaisesRegex(AssertionError, r"t=15 C\[0\]\[0\]"):
            final.check(0, (255,) + final.c[1:])
        self.assertEqual(sum(last == 15 for *_, last in cases()), 53)
        self.assertEqual(sum(not s.rst_n for s in by_key.values()), 3)
