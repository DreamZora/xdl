from struct import unpack_from
import unittest

from .. import firmware as fw
from .workload import check


def _program(profile):
    retry = int(profile == "retry")
    yield "CSR", "mstatus", 0x1800
    for i, value in enumerate((fw.SRC, fw.DST, fw.LENGTH, 1)):
        yield "W", 0x2000 + 4*i, value
    if profile == "race":
        yield "R", fw.SCRATCH, 0
    else:
        yield "R", 0x200c, 1
    for status in ([4, 2] if retry else [2]):
        yield "IRQ", status
        yield "CSR", "mcause", 0x8000000b
        yield "CSR", "mtval", 0
        yield "CSR", "mip", 2048
        yield "R", 0x200c, status
        yield "W", 0x200c, 2
        yield "R", 0x200c, 0
        yield "CSR", "mip", 0
        if status == 4:
            yield "W", 0x200c, 1
        yield "MRET",
    if profile == "race":
        yield "W", fw.SCRATCH, 1
    yield "CSR", "mstatus", 0x1888
    ram = bytearray(fw.data())
    ram[0x200:0x200+253] = ram[0x40:0x40+253]
    offsets = [i + k for i in range(0, 256, 4) for k in (0x40, 0x200)]
    for offset in offsets + [0x3c, 0x140, 0x1fc, 0x300]:
        yield "R", fw.DATA + offset, unpack_from("<I", ram, offset)[0]
    for offset, value in [(0x3f0, 1+retry), (0x3f4, retry), (0x3fc, 1)]:
        yield "W", fw.DATA + offset, value


class WorkloadTest(unittest.TestCase):
    def test_each_event_required(self):
        for profile in fw.PROFILES:
            events = list(_program(profile))
            self.assertEqual(check(events, profile)["exit"], 1)
            for i in range(len(events)):
                with self.subTest(profile=profile, index=i), self.assertRaises(ValueError):
                    check(events[:i] + events[i+1:], profile)

    def test_wrong_data(self):
        events = list(_program("race"))
        for addr in (fw.SCRATCH, fw.DST+252, fw.DATA+0x300, fw.IRQ_COUNT, fw.EXIT):
            i = next(i for i, event in enumerate(events) if event[1:2] == (addr,))
            kind, _, value = events[i]
            with self.subTest(addr=addr), self.assertRaises(ValueError):
                check(events[:i] + [(kind, addr, value ^ 256)] + events[i+1:], "race")
