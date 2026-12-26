"""Run the trap image with scripted AXI replies and inspect the firmware's own log."""
from struct import pack_into, unpack_from
import unittest

from ..axi_lite.cpu import QUIET
from .core import Processor
from .firmware import BASE, EXIT, HANDLER, events, expected, ram, verify


def run(base, *, available=True, byte=0x5A, duty=0):
    cpu = Processor(base)
    image, memory = expected(base), bytearray(1024)
    reads = {0x40000000: (3, 0), base+0x300: (2, 0), base+0x24: (0, duty),
             base+8: (0, 3 if available else 1), base+4: (0, byte)}
    polled, resumes = [], []
    reply = {}
    for _ in range(4000):
        p = cpu.outputs()
        cpu.step(dict(QUIET, awready=1, wready=1, arready=1) | reply)
        reply = {}
        if p["arvalid"]:
            addr = p["araddr"]
            if p["arprot"] == 4 and addr != 0x40000000:
                code, data = 0, unpack_from("<I", image, addr-BASE)[0]
            else:
                polled.append(addr)
                code, data = reads[addr]
            reply = dict(rvalid=1, rdata=data, rresp=code)
        if p["awvalid"]:
            addr = p["awaddr"]
            if EXIT <= addr < EXIT+1024:
                pack_into("<I", memory, addr-EXIT, p["wdata"])
                code = 0
            else:
                code = {0x40000000: 3, base+0x24: 2, base: 0}[addr]
            reply = dict(bvalid=1, bresp=code)
        if p["retire"] and p["insn"] == 0x30200073:
            resumes.append(p["next_pc"])
        if p["retire"] and p["mem_addr"] == EXIT and p["wmask"] == 15:
            return memory, resumes, polled
    raise AssertionError("trap firmware did not commit EXIT")


class FirmwareTests(unittest.TestCase):
    def test_log_and_return_addresses(self):
        for base in (0x1000, 0x2000):
            with self.subTest(base=base):
                memory, resumes, reads = run(base)
                self.assertEqual(memory, ram(base))
                self.assertEqual(resumes, [pc for _, _, _, pc in events(base)])
                self.assertEqual({cause for _, cause, _, _ in events(base)}, {*range(8), 11})
                self.assertEqual(reads.count(base+4), 1)
                self.assertEqual(len(resumes), 16)

    def test_firmware_detects_pwm_side_effect_and_uart_failures(self):
        for options, status, polls in (({"duty": 1}, 5, 0),
                                       ({"available": False}, 6, 16),
                                       ({"byte": 0x5B}, 6, 1)):
            with self.subTest(options=options):
                memory, _, reads = run(0x1000, **options)
                self.assertEqual(unpack_from("<I", memory)[0], status)
                self.assertEqual(reads.count(0x1008), polls)

    def test_image_drift(self):
        image = expected()
        moved = expected(0x2000)
        self.assertEqual(image[4:], moved[4:])
        with self.assertRaisesRegex(ValueError, "0x80000000"):
            verify(moved, image)
        broken = bytearray(image)
        broken[HANDLER-BASE] ^= 1
        with self.assertRaisesRegex(ValueError, "0x80000200"):
            verify(broken, image)
        with self.assertRaisesRegex(ValueError, "length"):
            verify(image[:-4], image)
        for check in (expected, events, ram):
            with self.assertRaisesRegex(ValueError, "IO base"):
                check(0x1004)
