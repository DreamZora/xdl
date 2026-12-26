"""Corrupt captured pins one at a time, without changing the CPU model."""
from hashlib import sha256
import unittest

from . import bus, firmware, system


def trace(base):
    rows = system.trace(firmware.expected(base), base)
    rows[0] = (*rows[0][:2], None)
    return rows


class BusAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = trace(0x1000)
        cls.image = firmware.expected()
        cls.ram = firmware.ram()

    def test_both_windows(self):
        for base in (0x1000, 0x2000):
            with self.subTest(base=base):
                rows = self.rows if base == 0x1000 else trace(base)
                ram = firmware.ram(base)
                report = bus.audit(rows, firmware.expected(base), base, ram)
                self.assertEqual(report["ports"], dict(m0=366, m1=0, s0=291, s1=65, s2=7))
                self.assertEqual(report["ram_sha256"], sha256(ram).hexdigest())
                self.assertEqual(report["apb"]["errors"], 2)
                uart = report["uart"]
                self.assertLess(uart["ready_at"], uart["rejected_at"])
                self.assertLess(uart["rejected_at"], uart["read_at"])

    def test_errors_and_log_words(self):
        for signal, active, reason in (
            ("m0_rresp", "m0_rresp", "m0 transfer"),
            ("s1_wdata", "s1_wvalid", "RAM transfer"),
            ("s2_awaddr", "s2_awvalid", "MMIO transfer"),
            ("rd_we", "trap", "fault side effects"),
        ):
            with self.subTest(signal=signal):
                rows = self.rows.copy()
                i = next(i for i, (_, _, pre) in enumerate(rows) if pre and pre[active])
                ins, out, pre = rows[i]
                rows[i] = ins, out, pre | {signal: pre[signal] ^ 1}
                with self.assertRaisesRegex(ValueError, reason):
                    bus.audit(rows, self.image, 0x1000, self.ram)
        # Every log word is checked even if all three interfaces agree.
        wrong = self.ram[:8] + b"\xff" + self.ram[9:]
        with self.assertRaisesRegex(ValueError, "RAM log and exit"):
            bus.audit(self.rows, self.image, 0x1000, wrong)

    def test_early_uart_pop_during_exception(self):
        rows = self.rows.copy()
        i = max(i for i, (_, _, pre) in enumerate(rows) if pre and pre["trap"])
        pins, out, pre = rows[i]
        self.assertEqual(out["uart_irq"], 1)
        rows[i] = pins, out | {"uart_irq": 0}, pre
        with self.assertRaisesRegex(ValueError, f"sample {i+1} uart_irq"):
            bus.audit(rows, self.image, 0x1000, self.ram)
