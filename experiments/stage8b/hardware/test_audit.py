"""Guard the structural checks against faults invisible in a pin trace."""
import unittest
from copy import deepcopy

from ..storage.oracle import Case
from .audit import direct, mapped, module_for, shape, state_bits


class HardwareAudit(unittest.TestCase):
    def setUp(self):
        self.case = Case("read_now", 2, 3)
        pins = dict(WR_CLK=[5], RD_DATA=[8, 9], WR_DATA=[10, 11], WR_EN=[12, 13])
        p = dict(SIZE="11", WIDTH="10", OFFSET="0", WR_PORTS="1", RD_PORTS="1",
                 RD_CLK_ENABLE="0", WR_CLK_ENABLE="1", WR_CLK_POLARITY="1", INIT="xxxxxx")
        self.bank = dict(type="$mem_v2", parameters=p, connections=pins)
        self.module = dict(cells={"cells": self.bank}, ports={"clk": dict(bits=[5])})

    def test_shape(self):
        self.assertEqual(shape(self.case, self.module), 0)
        direct(self.case, "rtlil", self.module)
        for key, bad in dict(SIZE="10", WIDTH="11", OFFSET="1", WR_PORTS="10",
                             RD_PORTS="10", WR_CLK_ENABLE="0", WR_CLK_POLARITY="0",
                             INIT="xx1xxx", RD_CLK_ENABLE="1").items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                module = deepcopy(self.module)
                module["cells"]["cells"]["parameters"][key] = bad
                direct(self.case, "rtlil", module)

    def test_image_order_and_coverage(self):
        image = (1, 0, 3)
        self.bank["parameters"]["INIT"] = "110001"
        gates = dict(ports=self.module["ports"], netnames={}, cells={})
        for i in range(6):
            gates["cells"][str(i)] = dict(type="$_DFFE_PP_", connections=dict(Q=[10+i], C=[5]))
        for i, word in enumerate(("01", "00", "11")):
            gates["netnames"][f"xumi$cells${i}"] = dict(attributes=dict(init=word), bits=[10+2*i, 11+2*i])
        for target, module in (("rtlil", self.module), ("gates", gates)):
            direct(self.case, target, module, image)
            for bad in (None, (1, 0), (1, 0, 4), tuple(reversed(image))):
                with self.subTest(target=target, bad=bad), self.assertRaises(ValueError):
                    direct(self.case, target, module, bad)
        gates["netnames"]["xumi$cells$1"]["bits"][0] = 11
        with self.assertRaisesRegex(ValueError, "cover"):
            direct(self.case, "gates", gates, image)

    def test_clock_and_duplicate(self):
        self.bank["connections"]["WR_CLK"] = [6]
        with self.assertRaisesRegex(ValueError, "clock"):
            shape(self.case, self.module)
        self.module["cells"]["duplicate"] = self.bank
        with self.assertRaisesRegex(ValueError, "one"):
            shape(self.case, self.module)

    def test_gates(self):
        cell = dict(type="$_DFFE_PP_", connections=dict(Q=[1], D=[2], C=[5], E=[6]))
        module = dict(cells={str(i): deepcopy(cell) for i in range(6)},
                      ports=self.module["ports"], netnames={})
        direct(self.case, "gates", module)
        self.assertEqual(mapped(module), dict(cells=6, flops=6))
        module["netnames"]["q"] = dict(attributes={"init": "0"})
        with self.assertRaisesRegex(ValueError, "initialization"):
            direct(self.case, "gates", module)
        module["netnames"].clear()
        module["cells"]["0"]["connections"]["C"] = [9]
        with self.assertRaisesRegex(ValueError, "clock"):
            direct(self.case, "gates", module)
        module["cells"]["0"]["connections"]["D"].append(3)
        with self.assertRaisesRegex(ValueError, "multi-bit"):
            direct(self.case, "gates", module)
        del module["cells"]["0"]
        with self.assertRaisesRegex(ValueError, "6 bits"):
            direct(self.case, "gates", module)
        with self.assertRaises(ValueError):
            direct(self.case, "gates", self.module)
        with self.assertRaises(ValueError):
            mapped(self.module)

    def test_ports_and_top(self):
        with self.assertRaisesRegex(ValueError, "ports"):
            module_for(self.case, {"Ram": dict(ports={})})
        with self.assertRaisesRegex(ValueError, "just"):
            module_for(self.case, {"Ram": {}, "Extra": {}})

    def test_state(self):
        self.assertEqual(state_bits(Case("fifo", 8, 1)), 11)
        self.assertEqual(state_bits(Case("fifo", 8, 3)), 30)
        self.assertEqual(state_bits(Case("read_old", 17, 5)), 102)
        self.assertEqual(state_bits(Case("read_new", 17, 5)), 102)
        self.assertEqual(state_bits(Case("read_now", 17, 5)), 85)

    def test_forwarding_is_explicit_and_has_six_distinct_registers(self):
        case = Case("read_new", 2, 3)
        module = self.module
        wires = module["netnames"] = {}
        for i, role in enumerate(("old", "same", "data", "lanes", "previous", "re")):
            width = 1 if role in ("same", "re") else case.width
            pins = [20+2*i+j for j in range(width)]
            wires[f"xumi$cells$ram${role}_q"] = dict(bits=pins)
            module["cells"][role] = dict(type="$sdff", connections=dict(Q=pins, CLK=[5]))
        direct(case, "rtlil", module, forwarding=True)
        with self.assertRaisesRegex(ValueError, "before synthesis"):
            direct(case, "rtlil", module)
        with self.assertRaisesRegex(ValueError, "synchronous"):
            direct(self.case, "rtlil", module, forwarding=True)
        module["cells"]["re"]["connections"]["CLK"] = [6]
        with self.assertRaisesRegex(ValueError, "six"):
            direct(case, "rtlil", module, forwarding=True)
        module["cells"]["re"]["connections"] = module["cells"]["same"]["connections"]
        with self.assertRaisesRegex(ValueError, "register for"):
            direct(case, "rtlil", module, forwarding=True)
