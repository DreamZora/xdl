import unittest

from . import INPUTS, OUTPUTS, RAM, ROM
from .vectors import Bench, groups, line


class CacheTests(unittest.TestCase):
    def test_all_pins(self):
        for name, rows in groups().items():
            with self.subTest(name=name):
                self.assertEqual(rows[0][0]["rst"], 1)
                for pins, after, before in rows:
                    self.assertEqual(pins.keys(), INPUTS.keys())
                    self.assertEqual(after.keys(), OUTPUTS.keys())
                    self.assertEqual(before.keys(), OUTPUTS.keys())

    def test_each_store_lane(self):
        for offset in (0, 4, 8, 12):
            b = Bench(d_on=1)
            b.access("W", RAM+offset, 9)
            self.assertEqual(b.access("R", RAM+offset), (9, []))
            self.assertEqual(b.access("R", RAM+32)[1], line("W", RAM) + line("R", RAM+32))
            self.assertEqual(b.memory[RAM+offset], 9)

    def test_reject_unaligned_request(self):
        with self.assertRaisesRegex(ValueError, "aligned"):
            Bench().access("F", ROM+1)
