"""Negative controls corrupt only captured signals. No internal DUT access."""
import unittest

from . import firmware, system, uart
from .audit import audit


def _trace(name):
    image = firmware.expected(name != "basic", 0x2000 if name == "moved" else 0x1000)
    rows = system.trace(name, image)
    rows[0] = (*rows[0][:2], None)
    return rows


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = _trace("full")

    def test_all_profiles(self):
        for name, samples, commits, exit_at, apb, extra in (
            ("basic", 744, 62, 744, 20, 0), ("full", 1140, 96, 1140, 30, 0),
            ("moved", 1140, 96, 1140, 30, 0), ("scale", 1786, 125, 1410, 181, 76),
            ("scale_plus", 1808, 127, 1410, 183, 77),
        ):
            with self.subTest(name=name):
                data = audit(name, _trace(name))
                self.assertEqual(data["samples"], samples)
                self.assertEqual((data["commits"], data["ports"]["s0"]), (commits, commits))
                self.assertEqual(data["exit_at"], exit_at)
                self.assertEqual(data["ports"]["m1"], 3+2*extra)
                self.assertEqual(data["ports"]["s2"], apb)
                self.assertEqual(data["apb"]["errors"], 2)
                self.assertEqual(data["pins"]["timer_irq_at"] - data["pins"]["timer_at"], 64)

    def test_duplicate_tx(self):
        rows = self.rows.copy()
        for i, bit in enumerate(uart.frame(0x41), 240):
            pins, after, old = rows[i]
            rows[i] = pins, dict(after, tx=bit), old
        with self.assertRaisesRegex(ValueError, "UART TX"):
            audit("full", rows)

    def test_alias_survives_setup_check(self):
        rows = self.rows.copy()
        for i in (346, 347):
            pins, after, before = rows[i]
            self.assertEqual(before["paddr"], 0x1010)
            rows[i] = pins, after, dict(before, paddr=0x1000)
        with self.assertRaisesRegex(ValueError, "s2 to APB"):
            audit("full", rows)

    def test_peer_status_and_pin_glitches(self):
        for n, pin in ((294, "uart_irq"), (347, "gpio_out"), (459, "pwm"),
                       (573, "timer_irq"), (681, "timer_irq"), (795, "spi_irq"),
                       (930, "i2c_irq"), (1104, "wd_reset")):
            with self.subTest(pin=pin, n=n):
                rows = self.rows.copy()
                inputs, after, old = rows[n-1]
                rows[n-1] = inputs, after | {pin: 1-after[pin]}, old
                with self.assertRaisesRegex(ValueError, f"sample {n} {pin}"):
                    audit("full", rows)
        for pin in ("miso", "sda_in"):
            with self.subTest(pin=pin):
                rows = self.rows.copy()
                inputs, after, old = rows[801]
                rows[801] = inputs | {pin: 1-inputs[pin]}, after, old
                with self.assertRaisesRegex(ValueError, f"sample 802 {pin}"):
                    audit("full", rows)

    def test_corrupted_exit_and_test_master(self):
        for pin, enable, reason in (("s1_wdata", "s1_wvalid", "RAM transfer"),
                                    ("m1_rresp", "m1_rvalid", "m1 transfer"),
                                    ("pc", "retire", "commit")):
            with self.subTest(pin=pin):
                rows = self.rows.copy()
                n = max(i for i, (_, _, pre) in enumerate(rows) if pre and pre[enable])
                inputs, after, old = rows[n]
                rows[n] = inputs, after, old | {pin: old[pin] ^ 2}
                with self.assertRaisesRegex(ValueError, reason):
                    audit("full", rows)
