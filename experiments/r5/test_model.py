"""Pin-level checks on the independent R5.3 firmware model, without a DUT."""
import unittest

from ..interconnect.model import DEVICE, MASTER, REQUEST
from ..interrupts import firmware
from ..mcu.system import port
from ..rv32.contract import BASE
from .model import Processor, trace


class Model(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = {(poll, fast): trace(firmware.expected(polling=poll), fast=fast)
                    for poll in (False, True) for fast in (False, True)}

    def test_live_polling_path(self):
        for (poll, fast), rows in self.runs.items():
            with self.subTest(poll=poll, fast=fast):
                self.assertEqual(len(rows), {(False, False): 1562, (False, True): 1398,
                                             (True, False): 1509, (True, True): 1351}[poll, fast])
                self.assertEqual(sum(pre["interrupt"] for _, _, pre in rows), 0 if poll else 5)
                self.assertEqual(sum(pre["retire"] for _, _, pre in rows),
                                 (160 if poll else 166) + 4*fast)
                reads = [(i, pre["prdata"]) for i, (_, _, pre) in enumerate(rows, 1)
                         if pre["penable"] and pre["pready"] and pre["paddr"] == 0x1074]
                # The read after service must observe a fully cleared controller.
                expected = [(244, 2), (279, 2), (314, 3)] if fast else [(278, 2), (318, 3)]
                self.assertEqual(reads[:-1], expected)
                self.assertEqual(reads[-1][1], 0)

    def test_first_fetch_waits_for_rom(self):
        for (poll, fast), rows in self.runs.items():
            with self.subTest(poll=poll, fast=fast):
                self.assertEqual(rows[2][2]["haddr"], BASE)
                self.assertEqual(rows[3][2]["s0_arprot"], 4)
                self.assertEqual(rows[3][2]["s0_arvalid"], 1)
                self.assertEqual(rows[4][0]["s0_rvalid"], 1)
                self.assertEqual(rows[4][2]["s0_rready"], 1)
                end = 4 if fast else 5
                self.assertEqual([p["hready"] for _, _, p in rows[:end+1]],
                                 [1, 1, 1] + [0]*(end-3) + [1])
                self.assertEqual(rows[end][2]["hrdata"], firmware.START[0])
                self.assertFalse(any(pre["hrdata"] for _, _, pre in rows[:end]))

    def test_bus_pins_and_inactive_payloads(self):
        bus = ("htrans", "haddr", "hsize", "hwrite", "hprot", "hburst",
               "hmastlock", "hwdata", "hrdata", "hready", "hresp")
        for name, rows in self.runs.items():
            previous = None
            for n, (pins, post, pre) in enumerate(rows, 1):
                at = f"{name} sample {n}"
                self.assertFalse(any(k.startswith(("m0_", "m1_")) for k in pins | post | pre), at)
                if previous is not None:
                    self.assertEqual([previous[k] for k in bus], [pre[k] for k in bus], at)
                previous = post
                if not pre["htrans"]:
                    self.assertEqual([pre[k] for k in bus[1:5]], [0, 0, 0, 3], at)
                for i in range(3):
                    prefix = f"s{i}_"
                    leaf = port(prefix, pre)
                    self.assertEqual(leaf.keys(), MASTER.keys() | (DEVICE.keys() if i == 2 else set()), at)
                    if i < 2:
                        self.assertEqual(port(prefix, pins).keys(), DEVICE.keys(), at)
                    for channel, fields in REQUEST.items():
                        if not leaf[channel+"valid"]:
                            self.assertFalse(any(leaf[k] for k in fields), at)

    def test_narrow_traffic_outside_model(self):
        with self.assertRaisesRegex(ValueError, "aligned word"):
            next(Processor()._transfer("R", 0x1004, 1))
