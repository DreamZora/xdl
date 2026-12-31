from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .generate import Config, Window, config, fabric, materialize


class ConfigTest(unittest.TestCase):
    def test_reject_before_emission(self):
        rom = Window("ROM", 0x80000000, 256)
        for invalid, reason in ((Window("RAM", 0x7FFFFFFF, 2), "s1 RAM overlaps s0 ROM"),
                                (Window("RAM", 0x800000FF, 2), "s1 RAM overlaps s0 ROM"),
                                (Window("RAM", 0x80000010, 1), "overlaps"),
                                (Window("ROM", 0, 4), "duplicates s0 name"),
                                (Window("BAD", -1, 10), "32-bit"),
                                (Window("BAD", 0xFFFFFFF0, 17), "32-bit"),
                                (Window("BAD", 1, 0), "32-bit"),
                                (Window("BAD", True, 8), "32-bit"),
                                (Window("BAD-NAME", 0, 4), "name")):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, reason):
                Config(2, (rom, invalid))
        for args in ((0, (rom,)), (3, (rom,)), (1, ()), (1, (rom,), "typo")):
            with self.assertRaises(ValueError):
                Config(*args)

    def test_adjacent_and_last_byte(self):
        cfg = Config(1, (Window("FIRST", 0, 8), Window("REST", 8, 2**32-8)))
        text = fabric(cfg)
        self.assertIn("let hit1 = !(choose_addr < 8)  // REST", text)
        self.assertNotIn("4294967296", text)
        self.assertNotIn("m1_", text)

    def test_independent_firmware_map_and_restore(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertEqual(materialize(folder, "dual"), "Fabric")
            original = {p: p.read_bytes() for p in folder.iterdir()}
            header = folder / "addresses.h"
            self.assertEqual(header.read_text().splitlines()[2:-1], [
                "#define XUMI_ROM_BASE 0x80000000u", "#define XUMI_ROM_SIZE 256u",
                "#define XUMI_RAM_BASE 0x80000100u", "#define XUMI_RAM_SIZE 256u",
                "#define XUMI_IO_BASE 0x00001000u", "#define XUMI_IO_SIZE 16u"])
            materialize(folder, "moved")
            self.assertIn("XUMI_IO_BASE 0x00002000u", header.read_text())
            materialize(folder, "dual")
            self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, original)

    def test_topology_is_bounded(self):
        for name in ("banks0", "banks50", "banks-1", "typo"):
            with self.assertRaises(ValueError):
                config(name)
        self.assertEqual(len(config("banks49").targets), 49)
