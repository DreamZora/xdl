import unittest

from .contract import expected
from .traces import pico_trace, sail_trace


READ = """mem[X,0x08000001C] -> 0xAE03
mem[X,0x08000001E] -> 0x1002
[19] [M]: 0x8000001C (0x1002AE03) lw x28, 0x100(x5) loop+16
mem[R,0x080000100] -> 0x0000000F
x28 <- 0x0000000F
"""
WRITE = """[20] [M]: 0x80000020 (0xFF2E0E93) addi x29, x28, -0xe loop+20
x29 <- 0x00000001
[21] [M]: 0x80000024 (0x11D2A423) sw x29, 0x108(x5) loop+24
mem[W,0x080000108] <- 0x00000001
"""
RVFI = """BUS 80000108 f 00000001
RET 0000000000000015 80000024 11d2a423 80000028 00 00000000 0 f 80000108 00000001
"""


class SailTrace(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(sail_trace(READ + WRITE), expected()[19:])

    def test_unsupported_or_extra_event(self):
        for bad in ("trap", "mem[R,0x080000100] <- 0x0000000F",
                    "mem[R,0x080000100] -> 0xFF", "x28 <- 0x00000000"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sail_trace(READ + bad)


class PicoTrace(unittest.TestCase):
    def test_bus_and_rvfi_are_independent(self):
        rows, bus, cycles = pico_trace(RVFI + "STOP 84")
        self.assertEqual(rows, expected()[21:])
        self.assertEqual(bus, [("W", 0x80000108, 15, 1)])
        self.assertEqual(cycles, 84)

    def test_unknown_or_incomplete(self):
        for bad in (RVFI, RVFI.replace("80000108", "80000x08") + "STOP 84",
                    RVFI + "STOP 84\nSTOP 85", RVFI + "STOP 84\n" + RVFI):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pico_trace(bad)
