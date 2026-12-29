"""Offline challenges for the HX1K inverse bit and mask audit."""
import unittest

from .layout import COLUMNS, FIELDS, ONES, mask_checks, pins, verify_fields, word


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
    def test_registered_mask_follows_the_actual_reset_input(self):
        ports = {k: dict(direction="input", bits=[i]) for i, k in enumerate(("clk", "rst", "we"))}
        mapped = dict(type="SB_DFFSR", parameters={}, connections=dict(C=[0], R=[1], D=[2], Q=[3]))
        pads = {k+"$sb_io": dict(type="SB_IO", connections={"D_IN_0": v["bits"]})
                for k, v in ports.items()}
        lc = dict(type="ICESTORM_LC",
                  parameters=dict(LUT_INIT="10", DFF_ENABLE="1", NEG_CLK="0",
                                  ASYNC_SR="0", SET_NORESET="0"),
                  connections=dict(CLK=[0], SR=[1], CEN=[], LO=[], COUT=[], I0=[2],
                                   I1=[], I2=[], I3=[], O=[3]))
        packed = dict(cells=dict(pads, ff=lc))
        for routed, module, reset in (
            (False, dict(ports=ports, cells={"ff": mapped}), mapped["connections"]["R"]),
            (True, packed, lc["connections"]["SR"]),
        ):
            self.assertEqual(pins(module, routed)(3, 1, True), COLUMNS[16] & ~COLUMNS[17])
            with self.assertRaises(ValueError):
                pins(module, routed)(3, 1)
            reset[0] = 2
            self.assertEqual(pins(module, routed)(3, 1, True), 0)
            reset[0] = 1
        for mode in ("ASYNC_SR", "SET_NORESET"):
            lc["parameters"][mode] = "1"
            with self.assertRaisesRegex(ValueError, "synchronous clear"):
                pins(packed, True)(3, 1, True)
            lc["parameters"][mode] = "0"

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
