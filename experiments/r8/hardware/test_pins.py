"""Adversarial pin-level traces, independent of any simulator output files."""

import unittest

from .pins import inspect


def fixture():
    # Independent clock schedule, one pulse, one GPIO interval, and UART 8N1.
    rows = []
    for step in range(24_001):
        enable = int(401 <= step < 601)
        rows.append([1, enable, enable, int(21 <= step < 23), int(step >= 1999), 0])
    for start, byte in zip([1001, 2001, 3201], [0x52, 0x38, 0x0a]):
        for cycle in range(250):
            bit = ((byte << 1) | 512) >> (cycle // 25) & 1
            for phase in range(4):
                rows[start+cycle*4+phase][0] = bit
    return ["".join(map(str, row)) for row in rows] + ["PASS"]


class Decode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lines = fixture()

    def test_back_to_back_and_delayed_frames(self):
        result = inspect("\n".join(self.lines))
        self.assertEqual(result["starts"], [1001, 2001, 3201])
        self.assertEqual(result["done"], 1999)
        self.assertEqual(result["bytes_hex"], "52380a")

    def test_pin_faults(self):
        for step, index, value, error in [
            (0, 0, "x", "uart_tx"), (49, 5, "1", "fault"), (22, 3, "0", "wd_reset"),
            (401, 1, "0", "gpio_o"), (403, 2, "z", "gpio_oe"), (2002, 4, "0", "done"),
            (1299, 0, "0", "uart_tx"), (1905, 0, "0", "uart_tx"), (5001, 0, "0", "uart_tx"),
        ]:
            rows = self.lines.copy()
            row = rows[step]
            self.assertNotEqual(row[index], value)
            rows[step] = row[:index] + value + row[index+1:]
            with self.subTest(step=step), self.assertRaisesRegex(ValueError, error):
                inspect("\n".join(rows))

    def test_missing_observation_or_marker(self):
        for rows in (self.lines[:-1], self.lines[1:], self.lines+["extra"]):
            with self.assertRaisesRegex(ValueError, "incomplete replay"):
                inspect("\n".join(rows))


if __name__ == "__main__":
    unittest.main()
