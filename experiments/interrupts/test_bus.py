"""Audit both firmware modes, then inject faults into the recorded wires."""
from hashlib import sha256
import unittest

from . import bus, firmware, system


def trace(image, base):
    rows = system.trace(image, base)
    rows[0] = (*rows[0][:2], None)
    return rows


class BusAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = firmware.expected()
        cls.ram = firmware.ram()
        cls.rows = trace(cls.image, 0x1000)

    def test_both_pages_and_dispatchers(self):
        for base in (0x1000, 0x2000):
            for polling in (False, True):
                with self.subTest(base=base, polling=polling):
                    image = firmware.expected(base, polling=polling)
                    rows = self.rows if image == self.image else trace(image, base)
                    report = bus.audit(rows, image, base, self.ram)
                    fetches = 160 if polling else 166
                    self.assertEqual(report["ports"], dict(m0=fetches+33, m1=0, s0=fetches, s1=12, s2=21))
                    self.assertEqual(report["ram_sha256"], sha256(self.ram).hexdigest())
                    self.assertEqual(report["apb"]["errors"], 0)
                    devices = report["devices"]
                    self.assertEqual(devices["ids"], [1, 2, 2])
                    self.assertLess(devices["ready_at"], devices["claims"][0])
                    self.assertLess(devices["read_at"], devices["completions"][0])
                    self.assertLess(devices["claims"][1], devices["gpio_rises"][1])
                    self.assertLess(devices["gpio_rises"][1], devices["completions"][1])

    def corrupt(self, i, side, name, reason):
        rows = self.rows.copy()
        row = list(rows[i])
        row[side] = row[side] | {name: row[side][name] ^ 1}
        rows[i] = tuple(row)
        with self.assertRaisesRegex(ValueError, reason):
            bus.audit(rows, self.image, 0x1000, self.ram)

    def test_bus_and_entry(self):
        for name, active, reason in (
            ("m0_rdata", "m0_rvalid", "m0 transfer"),
            ("s0_araddr", "s0_arvalid", "ROM transfer"),
            ("s1_wdata", "s1_wvalid", "RAM transfer"),
            ("s2_awaddr", "s2_awvalid", "MMIO transfer"),
            ("rd_we", "interrupt", "interrupt"),
        ):
            with self.subTest(name=name):
                i = next(i for i, (_, _, pre) in enumerate(self.rows) if pre and pre[active])
                self.corrupt(i, 2, name, reason)
        self.corrupt(1, 0, "m1_arvalid", "idle m1")
        claim = next(i for i, (_, _, pre) in enumerate(self.rows)
                     if pre and pre["penable"] and pre["paddr"] == 0x1078)
        self.corrupt(claim, 2, "prdata", "s2 to APB")
        wrong = self.ram[:8] + b"\xff" + self.ram[9:]
        with self.assertRaisesRegex(ValueError, "RAM log and exit"):
            bus.audit(self.rows, self.image, 0x1000, wrong)

    def test_wrong_claim_or_completion(self):
        for i, (n, access) in enumerate(bus._accesses(self.rows)):
            op, addr, mask, data, resp = access
            if addr == 0x1078:
                with self.subTest(sample=n, op=op):
                    events = list(bus._accesses(self.rows))
                    events[i] = n, (op, addr, mask, 3-data, resp)
                    with self.assertRaisesRegex(ValueError, "APB service"):
                        bus._devices(self.rows, events, 0x1000)

    def test_device_side_effects(self):
        for name in ("uart_irq", "irq_pending", "irq_active", "meip", "msip", "mtip", "mip"):
            with self.subTest(name=name):
                i = next(i for i, (_, out, _) in enumerate(self.rows) if out[name])
                self.corrupt(i, 1, name, f"sample {i+1} {name}")
        second = max(i for i, (pins, _, _) in enumerate(self.rows) if pins["gpio_in"])
        self.corrupt(second, 0, "gpio_in", "GPIO pulses")
        rx = next(i for i, (pins, _, _) in enumerate(self.rows) if not pins["rx"])
        self.corrupt(rx, 0, "rx", f"sample {rx+1} rx")
