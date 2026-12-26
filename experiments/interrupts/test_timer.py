"""Boundary landmarks independent of the generated APB schedules."""
import unittest

from ..mcu.basic import transfer
from .timer import Mtime, Msip


def edge(unit, **pins):
    return unit.step(dict.fromkeys(unit.INPUTS, 0) | pins)


def access(unit, addr, data=None, mask=None):
    setup, active = transfer(addr, data, mask)
    edge(unit, **setup)
    return edge(unit, **active)


class InterruptSources(unittest.TestCase):
    def test_counter_write_priority_and_half_preservation(self):
        unit = Mtime()
        access(unit, 4, 0x12345678)
        self.assertEqual(unit.mtime, 0x1234567800000001)
        access(unit, 0, 0xfffffffe)
        self.assertEqual(unit.mtime, 0x12345678fffffffe)
        access(unit, 4, 5)
        # The setup tick reached 0xffffffff. The write replaces its successor.
        self.assertEqual(unit.mtime, 0x5ffffffff)
        self.assertEqual(access(unit, 4)[2]["prdata"], 6)
        self.assertEqual(access(unit, 0)[2]["prdata"], 2)
        self.assertEqual(unit.mtimecmp, 0xffffffffffffffff)

    def test_rollover_and_unsigned_comparison(self):
        unit = Mtime()
        access(unit, 4, 0xffffffff)
        access(unit, 0, 0xfffffffe)
        self.assertEqual(unit.signals()["mtip"], 0)
        self.assertEqual(edge(unit)[1]["mtip"], 1)
        self.assertEqual(unit.mtime, 0xffffffffffffffff)
        self.assertEqual(edge(unit)[1]["mtip"], 0)
        self.assertEqual(unit.mtime, 0)
        access(unit, 12, 0x7fffffff)
        self.assertEqual(access(unit, 4, 0x80000000)[1]["mtip"], 1)

    def test_safe_rv32_compare_update_and_level(self):
        for safe in (False, True):
            with self.subTest(safe=safe):
                unit = Mtime()
                access(unit, 8, 100)
                access(unit, 12, 0)
                self.assertEqual(unit.mtime, 4)
                levels = []
                writes = ((8, 0xffffffff), (12, 1), (8, 1)) if safe else ((8, 1), (12, 1))
                for addr, data in writes:
                    for pins in transfer(addr, data):
                        levels.append(edge(unit, **pins)[1]["mtip"])
                self.assertEqual(levels, [0]*6 if safe else [0, 1, 1, 0])
                self.assertEqual(unit.mtimecmp, 0x100000001)
                access(unit, 0, 0xffffffff)
                self.assertEqual([edge(unit)[1]["mtip"] for _ in range(4)], [0, 1, 1, 1])
                self.assertEqual(access(unit, 8, 0xffff)[1]["mtip"], 0)

    def test_illegal_strobes_and_aliases(self):
        for cls, offsets in ((Mtime, (0, 4, 8, 12)), (Msip, (0,))):
            unit = cls()
            for addr in offsets:
                for mask in range(15):
                    self.assertEqual(access(unit, addr, 0xffffffff, mask)[2]["pslverr"], 1)
                    before = access(unit, addr, mask=mask+1)[2]
                    self.assertEqual((before["pslverr"], before["prdata"]), (1, 0))
            for addr in set(range(17)).difference(offsets) | {0x1000, 0xfffffffc}:
                self.assertEqual(access(unit, addr, 1)[2]["pslverr"], 1)
                self.assertEqual(access(unit, addr)[2]["pslverr"], 1)
            if cls is Mtime:
                self.assertEqual(unit.mtimecmp, 0xffffffffffffffff)
                self.assertEqual(unit.mtime, 4*(15*4 + 15))
            else:
                self.assertEqual(unit.pending, 0)

    def test_software_and_timer_independent(self):
        timer, soft = Mtime(), Msip()

        def send(target, addr, data=None):
            for pins in transfer(addr, data):
                edge(timer, **(pins | dict(psel=int(target is timer))))
                _, _, old = edge(soft, **(pins | dict(psel=int(target is soft))))
            return old["prdata"]

        send(timer, 8, 8)
        send(timer, 12, 0)
        send(soft, 0, 0xffffffff)
        self.assertEqual((soft.pending, timer.signals()["mtip"]), (1, 0))
        self.assertEqual(send(soft, 0), 1)
        self.assertEqual((soft.pending, timer.signals()["mtip"]), (1, 1))
        send(soft, 0, 0xfffffffe)
        self.assertEqual((soft.pending, timer.signals()["mtip"]), (0, 1))
        send(soft, 0, 3)
        send(timer, 8, 40)
        self.assertEqual((soft.pending, timer.signals()["mtip"]), (1, 0))

    def test_reset_cancels_access(self):
        for cls, signal in ((Mtime, "mtip"), (Msip, "msip")):
            unit = cls()
            access(unit, 0 if cls is Msip else 8, 1)
            if cls is Mtime:
                access(unit, 12, 0)
            setup, active = transfer(0, 1)
            edge(unit, **setup)
            _, after, before = edge(unit, **active, rst=1)
            self.assertEqual((before[signal], after[signal]), (1, 0))
            self.assertEqual(unit.registers({}), cls().registers({}))
