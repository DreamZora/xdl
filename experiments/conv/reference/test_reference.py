import unittest

from . import BIAS, convolve, fixtures, quantize


class ReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mixed, cls.probe, cls.limits = fixtures()

    def test_taps_across_all_rows_and_columns(self):
        # Derive the five expected planes directly from the pixel ramp.
        for y in range(5):
            for x in range(7):
                base = 27*y + 3*x - 94
                expected = (96*base, -101*(base+62), 2*(base+7), -(base+54), -128*(base+32))
                i = 35*y + 5*x
                self.assertEqual(self.probe.sums[i:i+5], expected, (y, x))

    def test_one_full_layer_reaches_both_extrema(self):
        self.assertEqual(self.limits.sums, (442368, -438912, 10752, -10880, 10880) * 35)
        self.assertEqual(self.limits.quantized, (127, -128, 127, -128, 127) * 35)
        # The last term of every 27-term dot product is significant.
        w = self.limits.weights
        missing = tuple(0 if i % 27 == 26 else x for i, x in enumerate(w))
        bad = convolve("missing", self.limits.pixels, missing)
        self.assertTrue(all(a != b for a, b in zip(bad.sums, self.limits.sums)))
        self.assertEqual(bad.quantized[:2], self.limits.quantized[:2])

    def test_signed_ties_and_clipping(self):
        self.assertEqual(BIAS, (128, -128, 127, -127, 0))
        ties = [(i, (v + BIAS[i % 5]) * 3, self.mixed.quantized[i])
                for i, v in enumerate(self.mixed.sums)
                if ((v + BIAS[i % 5]) * 3) % 256 == 128]
        self.assertEqual(ties, [(44, 14976, 58), (58, -11136, -44),
                                (79, -2688, -10), (141, 3456, 14)])
        self.assertEqual(self.mixed.quantized[:5], (-128, 90, 31, -30, 53))
        self.assertEqual(self.mixed.sums[-5:], (10092, -3458, 1032, -436, -3125))

    def test_every_unsaturated_input_and_the_tails(self):
        # Compare rational arithmetic with an integer sign-and-magnitude oracle.
        for n, bias in enumerate(BIAS):
            for x in (*range(-11000, 11001), -438912 + bias, 442368 + bias):
                q, r = divmod(abs(x) * 3, 256)
                if r > 128 or (r == 128 and q % 2):
                    q += 1
                expected = -min(128, q) if x < 0 else min(127, q)
                self.assertEqual(quantize(x - bias, n), expected, (x, n))

    def test_shape_and_lane_validation(self):
        a, b = self.mixed.pixels, self.mixed.weights
        for values in ((a[1:], b), (a, b+(0,)), ((-129,)+a[1:], b), (a, b[:-1]+(128,))):
            with self.assertRaises(ValueError):
                convolve("bad", *values)
        for n in (-1, 5):
            with self.assertRaises(ValueError):
                quantize(0, n)
