"""Offline challenges for the HX1K inverse bit and mask audit."""
import unittest

from .layout import COLUMNS, FIELDS, ONES, mask_checks, verify_fields, word


LANES = {
    256: [0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15],
    512: [8, 8, 12, 12, 10, 10, 14, 14, 9, 9, 13, 13, 11, 11, 15, 15],
}


def forward(depth):
    """Create a block by assigning complete physical rows, then concatenating hex."""
    source = [word(i) for i in range(depth)]
    stride = depth // 256
    rows = []
    for base in range(0, depth, stride):
        row = sum(((source[base + i % stride] >> bit) & 1) << i
                  for i, bit in enumerate(LANES[depth]))
        rows.append(f"{row:04x}")
    return source, {key: "".join(reversed(rows[16*i:16*i+16])) for i, key in enumerate(FIELDS)}


class Layout(unittest.TestCase):
    def test_inverse_all_bits_and_single_flip(self):
        for depth, key, offset in ((256, "INIT_A", 221), (512, "INIT_5", 109)):
            source, fields = forward(depth)
            lanes = LANES[depth]
            reverse = verify_fields(fields, depth, lanes, source)
            self.assertEqual(set(reverse), {(a, b) for a in range(depth) for b in lanes})
            self.assertEqual(reverse[173, 11], (key, offset))
            with self.assertRaises(ValueError):
                verify_fields(fields, depth, lanes[::-1], source)
            fields[key] = f"{int(fields[key], 16) ^ (1 << offset):064x}"
            with self.assertRaisesRegex(ValueError, rf"{key}\[{offset}\] row=173 bit=11"):
                verify_fields(fields, depth, lanes, source)
            fields.pop(key)
            with self.assertRaisesRegex(ValueError, "incomplete"):
                verify_fields(fields, depth, lanes, source)

    def test_write_inhibit_polarity_bank_and_enable(self):
        we, rst, bank = COLUMNS[16:]
        for depth, lanes in LANES.items():
            masks, idle = [], ONES
            for i, bit in enumerate(lanes):
                inhibit = rst | (ONES ^ we) | (ONES ^ COLUMNS[bit])
                if depth == 512:
                    inhibit |= (ONES ^ bank) if i % 2 else bank
                masks.append(inhibit)
                idle &= inhibit
            enable = ONES ^ idle
            mask_checks(depth, lanes, masks, enable)
            with self.assertRaisesRegex(ValueError, "MASK"):
                mask_checks(depth, lanes, [m ^ ONES for m in masks], enable)
            with self.assertRaisesRegex(ValueError, "MASK"):
                mask_checks(depth, lanes, [masks[1], masks[0], *masks[2:]], enable)
            with self.assertRaisesRegex(ValueError, "WCLKE"):
                mask_checks(depth, lanes, masks, we & ~rst)
            with self.assertRaisesRegex(ValueError, "width"):
                mask_checks(depth, lanes, masks[:-1], enable)
