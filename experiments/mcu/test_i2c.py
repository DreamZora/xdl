import unittest

from .i2c import IDLE, Model, Peer, suite


class I2c(unittest.TestCase):
    def test_apb_and_external_wire(self):
        _, result = suite()
        self.assertEqual(result["errors"], 11)
        self.assertEqual(result["after_reset"], [0x5D])
        frames = result["frames"]
        self.assertEqual([f["received"] for f in frames], [[0xA5], [], [], [0x38]])
        self.assertEqual([f["rises"] for f in frames], [19, 10, 19, 19])
        self.assertEqual([f["stretched"] for f in frames], [6, 5, 11, 0])
        self.assertEqual([f["status"] for f in frames], [1, 3, 3, 1])

    def test_busy_bus_delays_start_and_held_scl_prevents_progress(self):
        for pin in ("sda_in", "scl_in"):
            model = Model()
            held = IDLE | {pin: 0}
            write = dict(held, psel=1, pwrite=1, pstrb=15, pwdata=0x55)
            model.step(write)
            model.step(dict(write, penable=1))
            for _ in range(8):
                after = model.step(held)[1]
                self.assertFalse(after["sda_low"] or after["scl_low"] or after["i2c_irq"])
            self.assertEqual(model.step(IDLE)[1]["sda_low"], 1)
            model.step(IDLE)
            model.step(IDLE)
            stalled = model.step(IDLE)[1]
            self.assertFalse(stalled["scl_low"] or stalled["sda_low"])
            for _ in range(50):
                self.assertEqual(model.step(dict(IDLE, scl_in=0))[1], stalled)
            self.assertEqual(model.step(IDLE)[1]["scl_low"], 1)

    def test_open_drain_and_address_errors(self):
        for pin in ("scl_high", "sda_high"):
            with self.assertRaisesRegex(ValueError, "drive high"):
                Peer().step(dict(scl_low=0, sda_low=0) | {pin: 1})
        for fault in ("address", "ack"):
            peer = Peer(stretch={})

            def drive(scl, sda):
                peer.step(dict(scl_low=1-scl, sda_low=1-sda))

            drive(1, 0)
            for digit in f"{0xA2 if fault == 'address' else 0xA0:08b}":
                drive(0, int(digit))
                drive(1, int(digit))
            drive(0, 0)
            with self.assertRaisesRegex(ValueError, "address byte" if fault == "address"
                                        else "release SDA"):
                drive(1, int(fault == "address"))

    def test_premature_stop(self):
        peer = Peer()
        peer.step(dict(scl_low=0, sda_low=1))
        with self.assertRaisesRegex(ValueError, "premature STOP"):
            peer.step(dict(scl_low=0, sda_low=0))
