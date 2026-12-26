"""Validate rejection paths without requiring the cross-toolchain."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import build

HEADER = """Entry point address: 0x80000000
  [ 1] .text PROGBITS 80000000 001000 000008 00 AX 0 0 4
        Value: rv32i2p1
"""
SYMBOLS = "80000000 T _start\n80000004 T stop\n"
LISTING = "80000000: f03fa023 sw x3, -0x100(x31)\n80000004: 0000006f jal x0, 0x80000004\n"
IMAGE = bytes.fromhex("23a03ff0 6f000000")


def audit(info=HEADER, undefined="", symbols=SYMBOLS, listing=LISTING, image=IMAGE):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "image.bin").write_bytes(image)
        with patch.object(build, "run", side_effect=[info, undefined, symbols, listing]):
            build.audit(work, "test.elf")


class BuildTests(unittest.TestCase):
    def test_metadata_and_stop(self):
        audit()
        for bad in (dict(info=HEADER.replace("rv32i2p1", "rv32i2p1_m2p0")),
                    dict(info=HEADER.replace("0x80000000", "0x80000004")),
                    dict(info=HEADER + " [ 2] .ext PROGBITS 80000008 001008 000004 00 AX 0 0 4"),
                    dict(undefined="         U __mulsi3\n"),
                    dict(symbols=SYMBOLS.replace("stop", "other")),
                    dict(image=IMAGE[:-4] + bytes(4))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                audit(**bad)

    def test_skipped_extension_or_stale_instruction(self):
        for bad in (dict(listing=LISTING.splitlines()[1]),
                    dict(listing=LISTING.replace("sw", "fence.i")),
                    dict(image=bytes(4) + IMAGE[4:])):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "80000000"):
                audit(**bad)
