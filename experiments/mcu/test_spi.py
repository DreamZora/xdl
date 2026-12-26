import unittest

from .spi import INPUTS, Model, Peer, suite


class SpiTest(unittest.TestCase):
    def test_wire_timing_and_sampler_edge(self):
        rows, report = suite()
        self.assertEqual(report["transmitted"], [0xA6, 0x5B, 0x81])
        for launch, tx, expected_rx in ((3, 0xA6, 0x3C), (55, 0x5B, 0x96), (111, 0x81, 0x3C)):
            frame = rows[launch-1:launch+34]
            rising, falling = [], []
            for age, (pins, after, before) in enumerate(frame):
                self.assertEqual(after["cs_n"], int(age == 34))
                self.assertEqual(after["spi_irq"], int(age == 34))
                if after["sclk"] != before["sclk"]:
                    (rising if after["sclk"] else falling).append(age)
                if age and after["mosi"] != before["mosi"]:
                    self.assertTrue(before["sclk"] and not after["sclk"])
            self.assertEqual(rising, list(range(2, 32, 4)))
            self.assertEqual(falling, list(range(4, 33, 4)))

            def observed(edges, i, pin):
                return int("".join(str(frame[k][i][pin]) for k in edges), 2)

            self.assertEqual(observed(rising, 1, "mosi"), tx)
            self.assertEqual(observed(rising, 0, "miso"), expected_rx)
            if launch == 55:
                self.assertEqual(observed(falling, 0, "miso"), expected_rx ^ 255)

    def test_registers_busy_w1c_and_reset(self):
        rows, report = suite()
        self.assertEqual(report["errors"], [7, 45, 47, 49, 51])
        for tick, expected in ((5, 2), (9, 0), (39, 1), (41, 0x3C), (53, 1),
                               (57, 0x3C), (91, 0x96), (95, 0), (107, 0), (109, 0), (147, 0x3C)):
            pins, _, old = rows[tick-1]
            self.assertTrue(pins["psel"] and pins["penable"] and not pins["pwrite"])
            self.assertEqual((old["prdata"], old["pslverr"]), (expected, 0))
        self.assertEqual(rows[36][1]["spi_irq"], 1)  # Completion beats W1C.
        self.assertEqual(rows[92][1]["spi_irq"], 0)
        pins, after, before = rows[104]
        self.assertTrue(pins["rst"] and before["sclk"])
        self.assertEqual((after["sclk"], after["mosi"], after["cs_n"]), (0, 0, 1))

    def test_invalid_read_mask_and_aliases(self):
        model = Model()
        command = dict(dict.fromkeys(INPUTS, 0), psel=1, penable=1)
        for fields in (dict(paddr=4, pstrb=1), dict(paddr=8, pstrb=15),
                       dict(paddr=16, pwrite=1, pstrb=15), dict(paddr=1, pwrite=1, pstrb=15)):
            _, after, old = model.step(command | fields)
            self.assertEqual((old["pslverr"], old["prdata"], after["cs_n"]), (1, 0, 1))

    def test_reject_mosi_transition_on_rising_edge(self):
        peer = Peer()
        peer.step(dict(cs_n=0, sclk=0, mosi=1))
        with self.assertRaisesRegex(ValueError, "MOSI changed"):
            peer.step(dict(cs_n=0, sclk=1, mosi=0))
