"""Verify that all four assignments start with identical hardware and timing intent."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import ORDER, SCENARIOS, SOURCE, TIMING, packet, write_packet
from .grade import expected, scope


class Packets(unittest.TestCase):
    def test_assignment_materials(self):
        self.assertEqual(len(set(ORDER)), 4)
        for i in (0, 1):
            k, paired = ORDER[i], ORDER[3-i]
            self.assertEqual(k[0], paired[0])
            self.assertEqual(packet(k)["TASK.txt"].split("\n\n")[0],
                             packet(paired)["TASK.txt"].split("\n\n")[0])
            self.assertEqual(expected(k, False), expected(paired, False))
        for i in (0, 1):
            k, other = ORDER[i], ORDER[2+i]
            self.assertNotEqual(k[0], other[0])
            self.assertEqual({f: packet(k)[f] for f in SOURCE}, {f: packet(other)[f] for f in SOURCE})

    def test_only_budget_location_changes(self):
        raw, native = packet("a-scenario"), packet("a-timing")
        for name in SOURCE:
            if name in SCENARIOS:
                self.assertEqual(raw[name].split("\n[resets.")[0], native[name])
            elif name == TIMING:
                self.assertEqual(raw[name], "".join(line for line in native[name].splitlines(True)
                                                    if "reset " not in line))
            else:
                self.assertEqual(raw[name], native[name])
        for key in ORDER:
            with TemporaryDirectory() as root:
                dest = Path(root)/"packet"
                write_packet(key, dest)
                self.assertEqual(scope(key, dest, True), expected(key, True))
                with (dest/TIMING).open("a") as file:
                    file.write("// unrelated edit\n")
                with self.assertRaises(ValueError):
                    scope(key, dest, True)
