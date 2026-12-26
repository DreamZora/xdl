import json
from pathlib import Path
import unittest

from . import convolve, fixtures, quantize
from .report import bounds, report


def signed(value, width):
    sign = 1 << (width - 1)
    return (value + sign) % (2 * sign) - sign


class BoundTests(unittest.TestCase):
    def test_extremes_and_first_overflow(self):
        proof = bounds()
        for k, row in proof["dot"].items():
            terms = int(k)
            self.assertEqual(row["min"], -128 * 127 * terms)
            self.assertEqual(row["max"], -128 * -128 * terms)
        self.assertEqual(proof["dot"]["4"]["signed_bits"], 18)
        self.assertEqual(proof["dot"]["27"]["signed_bits"], 20)
        self.assertEqual(proof["numerator"]["signed_bits"], 22)
        # A 19-bit signed accumulator first fails on term 16. The negative
        # direction crosses on term 17. Both extremes occur in the same layer.
        lo, hi = min(fixtures()[-1].sums), max(fixtures()[-1].sums)
        for product, first in ((hi // 27, 16), (lo // 27, 17)):
            for k in range(1, 28):
                value = k * product
                self.assertEqual(signed(value, 19) == value, k < first)
                self.assertEqual(signed(value, 20), value)
        for sign in (-1, 1):
            safe, overflow = sign * 349525 * 3, sign * 349526 * 3
            self.assertEqual(signed(safe, 21), safe)
            self.assertNotEqual(signed(overflow, 21), overflow)
            self.assertEqual(signed(overflow, 22), overflow)

    def test_numerator_boundaries_are_reachable(self):
        # 21 equal products, one multiple of 128 and one unit-gain tap
        # in channel 4 reproduce both neighbouring values of each sign.
        for sign, large, tail in ((1, -128, -42), (-1, 127, 63)):
            for edge in (85, 86):
                pixels = [-128] * 189
                pixels[2 * 27 + 4] = sign * edge
                kernel = (large,) * 21 + (tail, 1, 0, 0, 0, 0)
                case = convolve("scale", tuple(pixels), (0,) * 108 + kernel)
                self.assertEqual(case.sums[4], sign * (349440 + edge))

    def test_round_before_clipping(self):
        # Channel 4 is unbiased. Rounding +127.5 into eight bits first
        # would turn a positive saturated result into the most negative one.
        self.assertEqual(signed(128, 8), -128)
        for value, expected in ((10879, 127), (10880, 127), (-10879, -127),
                                (-10880, -128), (-10965, -128), (-10966, -128)):
            self.assertEqual(quantize(value, 4), expected, value)

    def test_archive(self):
        saved = Path(__file__).with_name("results.json")
        self.assertEqual(report(), json.loads(saved.read_text()))
