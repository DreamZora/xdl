from fractions import Fraction
import unittest

from .cases import frozen


class FrozenChecks(unittest.TestCase):
    def test_inputs(self):
        frozen()

    def test_boundary_predictions(self):
        # Zero-bias lane. First failure in each neighbouring pair.
        for width, last in ((33, 1431655765), (21, 349525)):
            self.assertLess(3 * last, 1 << (width - 1))
            self.assertGreaterEqual(3 * (last + 1), 1 << (width - 1))
        for shift, first, rounded in ((8, 10880, 128), (7, 65472, 512)):
            gain = 3 if shift == 8 else 1
            for x in (first - 1, first):
                self.assertEqual(round(Fraction(x * gain, 1 << shift)),
                                 rounded - (x == first - 1))
