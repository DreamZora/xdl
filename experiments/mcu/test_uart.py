"""Local checks of APB side effects, timing and TX decoder controls."""
import unittest

from .uart import INPUTS, Model, decode, frame, suite

IDLE = dict.fromkeys(INPUTS, 0) | {"rx": 1}


class Uart(unittest.TestCase):
    def test_transmit_queue_and_reset(self):
        rows, report = suite()
        self.assertEqual(report["rejected"], 23)
        self.assertEqual(report["full_exchange"], 89)
        self.assertEqual(decode(rows), [65, 85, 163, 255, 0])
        self.assertEqual([i for i, (_, after, _) in enumerate(rows, 1)
                          if not after["tx"]][:4], [49, 50, 51, 52])
        for pins, after, before in rows:
            if not (pins["psel"] and pins["penable"]):
                for out in (before, after):
                    self.assertEqual((out["pslverr"], out["prdata"]), (0, 0))
            if pins["rst"]:
                self.assertEqual((after["tx"], after["uart_irq"]), (1, 0))

    def test_decode_faults(self):
        def samples(bits):
            return [(dict(rst=0), dict(tx=x), None) for x in bits]

        for bits, reason in ((frame(0x42)[:-1], "truncated"), (frame(8, stop=0), "stop"),
                             ([0, 1], "inside bit")):
            with self.assertRaisesRegex(ValueError, reason):
                decode(samples(bits))
        with self.assertRaisesRegex(ValueError, "reset"):
            decode([(dict(rst=1), dict(tx=0), None)])

    def test_read_while_receiving_and_overrun(self):
        uart = Model()
        read = dict(IDLE, psel=1, paddr=4)
        for pin in frame(0xA5)[:-1]:
            self.assertEqual(uart.step(dict(IDLE, rx=pin))[1]["uart_irq"], 0)
        self.assertEqual(uart.step(read)[1]["uart_irq"], 0)
        _, after, before = uart.step(dict(read, penable=1))
        self.assertEqual((before["prdata"], after["prdata"], after["uart_irq"]), (0, 0xA5, 1))
        for pin in frame(0x33) + [1]:
            uart.step(dict(IDLE, rx=pin))
        self.assertEqual(uart.step(read)[1]["uart_irq"], 1)
        _, after, before = uart.step(dict(read, penable=1))
        self.assertEqual((before["prdata"], after["prdata"], after["uart_irq"]), (0xA5, 0, 1))
        self.assertEqual(uart.outputs(dict(read, penable=1, paddr=8))["prdata"], 5)

    def test_collision_and_w1c(self):
        rows, report = suite()
        self.assertEqual(report["rx_reads"], [0, 0x65, 0, 0xA5, 0x3C, 0x6C, 0])
        clears = [(p["pwdata"], before["pslverr"], after["uart_irq"])
                  for p, after, before in rows if p["penable"] and p["pwrite"] and p["paddr"] == 12]
        self.assertEqual(clears, [(4, 0, 1), (8, 0, 1), (12, 1, 1), (8, 0, 1), (4, 0, 0)])
        collision = next(after for p, after, before in rows
                         if p["paddr"] == 4 and before["prdata"] == 0xA5)
        self.assertEqual((collision["uart_irq"], collision["prdata"]), (1, 0x3C))
