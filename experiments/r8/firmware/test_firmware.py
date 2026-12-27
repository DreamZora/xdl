from struct import unpack_from
import unittest

from . import BASE, DATA, DST, FIRST, LAST, MRET_PC, RESULT_PC, SRC, STOP, TX, data, expected, image
from .check import execute


class FirmwareTest(unittest.TestCase):
    def test_layout(self):
        boot = image()
        self.assertEqual(len(boot), 1024)
        self.assertEqual(unpack_from("<I", boot, MRET_PC-BASE)[0], 0x30200073)
        self.assertEqual(unpack_from("<I", boot, RESULT_PC-BASE)[0], 0x00542e23)
        self.assertEqual(unpack_from("<I", boot, STOP-BASE)[0], 0x6f)
        self.assertEqual(unpack_from("<I", data(), SRC-DATA)[0], 0xdeadbeef)
        self.assertEqual(unpack_from("<I", expected(), DST-DATA)[0], FIRST)
        self.assertEqual(unpack_from("<I", expected(), DST-DATA+252)[0], LAST)

    def test_uart_waits(self):
        for blocked in (0, 2, 10):
            with self.subTest(blocked=blocked):
                result = execute(blocked=blocked)
                self.assertEqual(bytes.fromhex(result["tx"]), TX)
                self.assertEqual(result["result"], 1)
                self.assertEqual(result["interrupts"], result["returns"])

    def test_faults(self):
        for fault, want in (("gpio", 8), ("copy", 4), ("tail", 5), ("guard", 6), ("irq", 7)):
            with self.subTest(fault=fault):
                row = execute(fault=fault)
                self.assertEqual((row["signature"], row["result"], row["tx"]), (want, 2, ""))
