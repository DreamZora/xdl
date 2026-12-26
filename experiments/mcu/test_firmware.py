"""Execute the audited words against scripted replies, independent of APB timing."""
from struct import unpack_from
import unittest

from ..axi_lite.cpu import QUIET
from .core import Processor
from .firmware import BASE, EXIT, expected, verify


def run(full=True, page=0x1000, *, bad=None):
    image = expected(full, page)
    cpu = Processor(page)
    # Static status for the fast path, with timer status cleared on W1C.
    reads = {EXIT+4: 0x321, page+8: 3, page+4: 0x5A, page+0x14: 0x35,
             page+0x38: 63, page+0x3C: 1, page+0x44: 1, page+0x48: 0x3C, page+0x54: 1}
    if bad:
        reads[bad[0]] = bad[1]
    writes, polled = [], []
    reply = {}
    for _ in range(1500):
        pins = cpu.outputs()
        cpu.step(dict(QUIET, awready=1, wready=1, arready=1) | reply)
        reply = {}
        if pins["arvalid"]:
            addr = pins["araddr"]
            if pins["arprot"] == 4:
                value = unpack_from("<I", image, addr-BASE)[0]
            else:
                polled.append(addr)
                value = reads[addr]
            reply = dict(rvalid=1, rdata=value)
        if pins["awvalid"]:
            addr = pins["awaddr"]
            writes.append((addr, pins["wstrb"], pins["wdata"]))
            if addr == page+0x3C and pins["wdata"] == 1:
                reads[addr] = 0
            reply = dict(bvalid=1)
        if pins["retire"] and pins["mem_addr"] == EXIT and pins["wmask"] == 15:
            return writes, polled
    raise AssertionError("poll firmware did not commit an exit code")


class PollTests(unittest.TestCase):
    def test_success_sequence_and_relocation(self):
        for page in (0x1000, 0x2000):
            for full in (False, True):
                writes, reads = run(full, page)
                basic = [(EXIT+4, 15, 0x321), (page, 1, 0x41), (page+16, 15, 0x123),
                         (page+16, 2, 0x5A00), (page+36, 15, 3), (page+32, 15, 1),
                         (page+52, 15, 64), (page+48, 15, 1), (page+48, 15, 0), (page+60, 15, 1)]
                extra = [(page+64, 15, 0xA6), (page+80, 15, 0xA5), (page+96, 15, 256),
                         (page+100, 15, 0x5A), (page+96, 15, 0)]
                self.assertEqual(writes, basic + (extra if full else []) + [(EXIT, 15, 1)])
                self.assertEqual(reads.count(page+4), 1)
                self.assertEqual(reads.count(page+0x3C), 2)

    def test_error_signatures_and_finite_polls(self):
        for addr, value, code in ((EXIT+4, 0, 2), (0x1008, 0, 3), (0x1008, 1, 4),
                                  (0x1004, 0x5B, 4), (0x1014, 0, 5), (0x1038, 64, 6),
                                  (0x103C, 0, 6), (0x1048, 0x3D, 7), (0x1054, 3, 8)):
            with self.subTest(addr=hex(addr), value=value):
                writes, reads = run(bad=(addr, value))
                self.assertEqual(writes[-1], (EXIT, 15, code))
                if addr == 0x1008:
                    self.assertEqual(reads.count(addr), 16 + value)
                if addr == 0x103C:
                    self.assertEqual(reads.count(addr), 16)

    def test_image_drift(self):
        base, moved = expected(False), expected(False, 0x2000)
        self.assertEqual(base[4:], moved[4:])
        self.assertEqual(base[:-8], expected(True)[:260])
        with self.assertRaisesRegex(ValueError, "IO base"):
            expected(False, 0x1004)
        with self.assertRaisesRegex(ValueError, "0x80000000"):
            verify(moved, base)
        with self.assertRaisesRegex(ValueError, "0x80000088"):
            verify(base[:136] + bytes(4) + base[140:], base)
        with self.assertRaisesRegex(ValueError, "length"):
            verify(base[:-4], base)
