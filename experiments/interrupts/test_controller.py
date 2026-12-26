"""Independent landmarks for APB claim, completion and interrupt admission."""
import unittest

from ..mcu.basic import transfer
from .controller import INPUTS, Model, source, unit


def cycle(model, high=0, **request):
    return model.step(dict.fromkeys(INPUTS, 0) | dict(sources=high) | request)


def access(model, addr, data=None, *, high=0, mask=None):
    setup, active = transfer(addr, data, mask)
    cycle(model, high, **setup)
    return cycle(model, high, **active)[2]


class InterruptController(unittest.TestCase):
    def test_width_and_id_numbering(self):
        for count in (0, 33, -1, 2.5, True):
            for factory in (Model, source, unit):
                with self.assertRaisesRegex(ValueError, "1..32"):
                    factory(count)
        for n in range(1, 33):
            dut = Model(n)
            mask = (1 << n) - 1
            access(dut, 0, 0xffffffff)
            self.assertEqual(access(dut, 0)["prdata"], mask)
            self.assertEqual(cycle(dut, 0xffffffff ^ mask)[1]["irq_pending"], 0)
            cycle(dut, 1 << (n-1))
            self.assertEqual(access(dut, 8, high=1 << (n-1))["prdata"], n)

    def test_level_held_through_completion_and_explicit_clear(self):
        dut = Model()
        access(dut, 0, 15)
        # All three live levels pending. ID 1 has priority.
        self.assertEqual(access(dut, 8, high=13)["prdata"], 1)
        self.assertEqual(access(dut, 8, high=13)["prdata"], 0)
        self.assertEqual(access(dut, 4, high=13)["prdata"], 13)
        self.assertEqual(access(dut, 12, high=13)["prdata"], 1)
        self.assertEqual(access(dut, 8, 1, high=13)["meip"], 0)
        self.assertEqual(access(dut, 8, high=13)["prdata"], 1)
        for active, high, next_id in ((1, 12, 3), (3, 8, 4), (4, 0, 0)):
            self.assertEqual(access(dut, 8, active, high=high)["pslverr"], 0)
            self.assertEqual(access(dut, 8, high=high)["prdata"], next_id)

    def test_masked_pulses_and_claim_race(self):
        dut = Model()
        cycle(dut, 2)
        self.assertEqual(access(dut, 8)["prdata"], 0)
        self.assertEqual(access(dut, 4)["prdata"], 2)
        access(dut, 0, 2)
        setup, read = transfer(8)
        self.assertEqual(cycle(dut, **setup)[1]["irq_active"], 0)
        _, after, before = cycle(dut, 2, **read)
        self.assertEqual((before["meip"], before["prdata"]), (1, 2))
        self.assertEqual((after["meip"], after["irq_active"], after["irq_pending"]), (0, 2, 2))
        # Additional rises coalesce. A held GPIO is not a new edge.
        cycle(dut, 0)
        cycle(dut, 2)
        access(dut, 8, 2, high=2)
        self.assertEqual(access(dut, 8, high=2)["prdata"], 2)
        access(dut, 8, 2, high=2)
        self.assertEqual(access(dut, 8, high=2)["prdata"], 0)
        cycle(dut, 0)
        self.assertEqual(cycle(dut, 2)[1]["meip"], 1)

    def test_errors_preserve_enable_pending_and_active(self):
        dut = Model()
        access(dut, 0, 15)
        cycle(dut, 2)
        for mask in range(1, 16):
            self.assertEqual(access(dut, 8, mask=mask)["pslverr"], 1)
            self.assertEqual(access(dut, 0, 0, mask=mask-1)["pslverr"], 1)
        self.assertEqual(access(dut, 0)["prdata"], 15)
        self.assertEqual(access(dut, 8)["prdata"], 2)
        for addr, value in ((4, 2), (12, 2), (8, 0), (8, 1), (8, 0x10002), (0x1008, 2)):
            self.assertEqual(access(dut, addr, value)["pslverr"], 1)
            self.assertEqual(access(dut, 12)["prdata"], 2)
        self.assertEqual(access(dut, 8, 2)["pslverr"], 0)
        self.assertEqual(access(dut, 8, 2)["pslverr"], 1)

    def test_trace_arbitration_and_reset(self):
        for count in (1, 4, 32):
            rows, report = unit(count).suite()
            first = [1, 1] + ([2, 2, 2] if count > 1 else [])
            ids = first + list(range(1, count+1))
            self.assertEqual(report["completions"], ids)
            self.assertEqual(report["claims"], ids + [1])
            self.assertEqual(report["errors"], 71)
            self.assertEqual(report["resets"], 4)
            for pins, after, _ in rows:
                if pins["rst"]:
                    self.assertEqual(after["irq_active"], 0)
                    self.assertEqual(after["meip"], 0)
                    self.assertEqual(after["irq_pending"], pins["sources"] & (1 if count == 1 else 13))
            self.assertEqual(rows[-1][1]["irq_pending"], 0)
