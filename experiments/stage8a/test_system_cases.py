"""The comparisons use byte-identical images, ports and independent vectors."""
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
import unittest

from .system_cases import byte_fault, prepare, require, vectors_hash


class Inputs(unittest.TestCase):
    def test_both_sides_of_replay_are_pinned(self):
        row = ({"i": 1}, {"q": 0}, {"q": 1})
        key = vectors_hash([row, row])
        for idx in range(3):
            other = list(row)
            other[idx] = {name: value ^ 1 for name, value in row[idx].items()}
            with self.assertRaisesRegex(ValueError, "vectors_sha256 differs"):
                require(dict(vectors_sha256=vectors_hash([row, other])),
                        dict(vectors_sha256=key), "corrupted")

    @unittest.skipUnless(all(which(t) for t in ("clang", "llvm-readelf", "llvm-objcopy", "llvm-nm"))
                         and (which("ld.lld-21") or which("ld.lld")), "requires RV32 LLVM tools")
    def test_first_wrong_byte_uses_previous_firmware(self):
        with TemporaryDirectory() as tmp:
            for name, n, value in (("irq", 544, 0x1079), ("traps", 1856, 0x40000003)):
                with self.subTest(profile=name):
                    case = prepare(Path(tmp) / name, name)
                    rows, fault = byte_fault(case)
                    self.assertEqual(len(rows), n)
                    self.assertEqual(fault["expected"], value)
                    self.assertEqual(fault["actual"], value & ~3)
                    rows[-1][1]["mtval"] &= ~3
                    with self.assertRaisesRegex(ValueError, "original byte address"):
                        byte_fault(case)
