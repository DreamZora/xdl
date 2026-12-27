"""Offline boundary checks. No upstream material is required."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import (FEATURE_SIZE, OUTPUT_SIZE, WEIGHT_SIZE, conv, feature_offset,
               int8, output_offset, round_sum, stages, weight_offset)


class ReferenceTests(unittest.TestCase):
    def test_weight_layout_is_dense(self):
        offsets = {weight_offset(k, y, x, c) for k in range(25) for y in range(5)
                   for x in range(5) for c in range(55)}
        self.assertEqual(offsets, set(range(34375)))
        self.assertEqual(weight_offset(7, 4, 4, 47), 9599)
        self.assertEqual(weight_offset(7, 4, 4, 54), 10999)
        self.assertEqual(weight_offset(24, 4, 4, 54), 34374)

    def test_round_ties_and_limits(self):
        self.assertEqual([round_sum(i) for i in (-25, -24, -23, -8, -7, 7, 8, 23, 24, 25)],
                         [-2, -2, -1, -1, 0, 0, 1, 1, 2, 2])
        self.assertEqual((int8(2040), int8(-2056)), (127, -128))

    def test_last_channel_and_guards(self):
        f, w = bytearray(FEATURE_SIZE), bytearray(WEIGHT_SIZE)
        # Last kernel, last tap and last channel. Only outputs with x=6 or
        # y=11 sample padding there. The first point reads (2, 2, 54).
        w[34374] = 0xff
        w[34375:] = bytes([0x7f]) * (len(w)-34375)
        f[6*0x21c0 + 2*256 + 2*8 + 6] = 56
        f[6*0x21c0 + 2*256 + 2*8 + 7] = 0xab
        expected = bytearray(OUTPUT_SIZE)
        for y in range(12):
            for x in range(7):
                if y == 11 or x == 6:
                    expected[0x4800 + y*512 + x*8] = 0xf8
        expected[0x4800] = 0xfc
        self.assertEqual(conv(bytes(f), bytes(w)), expected)

    def test_outer_offsets(self):
        self.assertEqual(feature_offset(32, 23, 54), 0xeb3e)
        self.assertEqual(output_offset(11, 6, 24), 0x5e30)
        with self.assertRaises(ValueError):
            conv(bytes(FEATURE_SIZE), bytes(34375))

    def test_corrupt_mask_stops_at_first_dot(self):
        # The first input is padding (123) on every lane. Clearing its first
        # nonzero mask bit is observable even with a zero product.
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"events.log"
            path.write_text("N5 dot 42 TOP.u_partition_ma.u_mac_0 7b7b7b7b7b7b7b7b "
                            "0 fe 00 ff ff 0 1 0 0\n")
            with self.assertRaisesRegex(ValueError, "CMAC tick 42 lane 0"):
                stages(path, bytes(FEATURE_SIZE), bytes(WEIGHT_SIZE))
