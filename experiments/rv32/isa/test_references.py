"""Counterexamples for lane normalization in the R3 external monitors."""
import unittest

from ..contract import BASE, SIZE
from .references import pico_commits, sail_commits

SAIL = """[0] [M]: 0x80000000 (0x02629123) sh x6, 0x22(x5)
mem[W,0x080000022] <- 0xFF80
[1] [M]: 0x80000004 (0x02328383) lb x7, 0x23(x5)
mem[R,0x080000023] -> 0xFF
x7 <- 0xFFFFFFFF
"""
PICO = """RET 0 80000000 800002b7 80000004 05 80000000 0 0 00000000 00000000
RET 1 80000004 f8000313 80000008 06 ffffff80 0 0 00000000 00000000
BUS 80000020 c ff80ff80
RET 2 80000008 02629123 8000000c 00 00000000 0 c 80000020 ff80ff80
BUS 80000020 0 ff800000
RET 3 8000000c 02328383 80000010 07 ffffffff f 0 80000020 ff800000
STOP 24
"""


class ExternalTests(unittest.TestCase):
    def test_lane_values_and_gpr_are_distinct(self):
        sail = sail_commits(SAIL)
        pico, cycles = pico_commits(PICO, bytes(SIZE))
        self.assertEqual(cycles, 24)
        for rows in (sail, pico[-2:]):
            self.assertEqual(rows[0].memory, ("W", BASE+34, 12, 0xFF800000))
            self.assertEqual(rows[1].memory, ("R", BASE+35, 8, 0xFF000000))
            self.assertEqual(rows[1].write, (7, 0xFFFFFFFF))

    def test_malformed_sail(self):
        for bad in (SAIL.replace("0xFF80", "0xFFF"), SAIL.replace("0022]", "0023]"),
                    SAIL.replace("<-", "->", 1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sail_commits(bad)

    def test_wrong_pico_word_or_handshake(self):
        bus = "BUS 80000020 c ff80ff80\n"
        for bad in (PICO.replace(bus, ""), PICO.replace(bus, bus*2),
                    bus + PICO.replace(bus, ""), PICO.replace(" c ", " 3 "),
                    PICO.replace("ff80ff80", "ff81ff81", 1),
                    PICO.replace("ff800000", "ff801234"),
                    PICO.replace("80000020", "80000024")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pico_commits(bad, bytes(SIZE))
