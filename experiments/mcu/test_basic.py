"""Independent bus, waveform and event landmarks for three APB peripherals."""
import unittest

from .basic import Gpio, Pwm, Timer, transfer


def tick(unit, **changes):
    return unit.step(dict.fromkeys(unit.INPUTS, 0) | changes)


def access(unit, addr, data=None, mask=None, **pins):
    setup, active = transfer(addr, data, mask)
    tick(unit, **setup, **pins)
    return tick(unit, **active, **pins)


class Basic(unittest.TestCase):
    def test_complete_traces_setup_alias_and_read_strobes(self):
        for cls in (Gpio, Pwm, Timer):
            rows, _ = cls.suite()
            self.assertEqual(rows[0][0]["rst"], 1)
            for pins, after, before in rows:
                for sample in (before, after):
                    self.assertEqual(sample["pready"], 1)
                    if not (pins["psel"] and pins["penable"]):
                        self.assertEqual(sample["pslverr"], 0)
                    elif (pins["paddr"] >= 16 or pins["paddr"] % 4
                          or (not pins["pwrite"] and pins["pstrb"])):
                        self.assertEqual(sample["pslverr"], 1)
                    if (not pins["psel"] or not pins["penable"]
                            or pins["pwrite"] or sample["pslverr"]):
                        self.assertEqual(sample["prdata"], 0)

    def test_gpio_strobes_live_pins_and_read_only(self):
        for mask in range(16):
            gpio = Gpio()
            access(gpio, 0, 0xCAFEBABE)
            _, after, before = access(gpio, 0, 0x01234567, mask)
            select = sum(0xFF << (8*i) for i in range(4) if mask >> i & 1)
            value = (0xCAFEBABE & ~select) | (0x01234567 & select)
            self.assertEqual(before["gpio_out"], 0xCAFEBABE)
            self.assertEqual(after["gpio_out"], value)
            self.assertEqual(after["pslverr"], 0)
            self.assertEqual(access(gpio, 4, 0)[2]["pslverr"], 1)
            self.assertEqual(access(gpio, 4, gpio_in=0xDCCBBAA9)[2]["prdata"], 0xDCCBBAA9)
            self.assertEqual(access(gpio, 0)[2]["prdata"], value)

    def test_pwm_full_periods_and_disable(self):
        for duty in range(9):
            unit = Pwm()
            access(unit, 4, duty)
            access(unit, 0, 1)
            levels = [tick(unit)[2]["pwm"] for _ in range(16)]
            self.assertEqual(levels, ([1]*duty + [0]*(8-duty))*2)
            self.assertEqual(access(unit, 0, 0)[1]["pwm"], 0)
            self.assertEqual(access(unit, 8)[2]["prdata"], 0)

    def test_control_limits_and_partial_writes(self):
        for unit, rejected, default in ((Pwm(), (9, 0x10001), 0),
                                        (Timer(), (0, 65536, 0x10001), 16)):
            for mask in range(15):
                self.assertEqual(access(unit, 4, 2, mask)[2]["pslverr"], 1)
            for data in rejected:
                self.assertEqual(access(unit, 4, data)[2]["pslverr"], 1)
            self.assertEqual(access(unit, 4)[2]["prdata"], default)
            self.assertEqual(access(unit, 8, 1)[2]["pslverr"], 1)
            self.assertEqual(access(unit, 0, 3)[2]["pslverr"], 1)
            self.assertEqual(access(unit, 0)[2]["prdata"], 0)

    def test_timer_w1c_collision_period_reload_and_disable(self):
        unit = Timer()
        access(unit, 4, 2)
        access(unit, 0, 1)
        _, after, before = access(unit, 12, 1)
        self.assertEqual((before["timer_irq"], after["timer_irq"]), (0, 1))
        access(unit, 0, 0)
        self.assertEqual(access(unit, 8)[2]["prdata"], 0)
        self.assertEqual(access(unit, 12, 0)[1]["timer_irq"], 1)
        self.assertEqual(access(unit, 12, 1)[1]["timer_irq"], 0)
        access(unit, 0, 1)
        self.assertEqual(access(unit, 4, 65535)[1]["timer_irq"], 1)
        self.assertEqual(access(unit, 12, 1)[1]["timer_irq"], 0)
        self.assertEqual(access(unit, 8)[2]["prdata"], 3)
        self.assertEqual(access(unit, 4)[2]["prdata"], 65535)
        access(unit, 4, 1)
        self.assertEqual(tick(unit)[1]["timer_irq"], 1)
        self.assertEqual(tick(unit, rst=1)[1]["timer_irq"], 0)
        self.assertEqual(access(unit, 4)[2]["prdata"], 16)
