import json
from pathlib import Path
from struct import unpack_from
import unittest

from . import layout as spec
from ..conv.reference import convolve


class Layout(unittest.TestCase):
    def test_minimum_and_boundaries(self):
        self.assertEqual(189+135+700, 1024)
        self.assertEqual(spec.report()["minimum_tensor_bytes"], 1199)
        region = spec.Region("packed", 0, 1199)
        for cap in (1024, 1199):
            with self.assertRaisesRegex(ValueError, "needs 1200"):
                spec.check_regions([region], cap)
        spec.check_regions([region], 1200)
        for bad, reason in ((spec.Region("late", 4092, 5), "capacity"),
                            (spec.Region("alias", 188, 4), "overlap"),
                            (spec.Region("unaligned", 1199, 1), "alignment")):
            with self.assertRaisesRegex(ValueError, reason):
                spec.check_regions([bad, region], 4096)
        with self.assertRaisesRegex(ValueError, "capacity"):
            spec.check_regions([spec.Region("wrap", 0xfffffffc, 5)], 1 << 32)

    def test_byte_image(self):
        before, after = spec.initial(), spec.expected()
        self.assertEqual((len(before), len(after)), (4096, 4096))
        self.assertEqual((before[:4], after[:4]), (bytes(4), bytes([1, 0, 0, 0])))
        self.assertTrue(all(before[4:16]))
        copy = bytearray(before)
        copy[0] = 1
        for start, case in zip((0, 2048), spec.JOBS, strict=True):
            meta = unpack_from("<7i", before, start+16)
            self.assertEqual(meta, (128, -128, 127, -127, 0, 3, 8))
            inputs = unpack_from("<189b", before, start+64)
            weights = unpack_from("<135b", before, start+256)
            self.assertEqual(convolve(case.name, inputs, weights), case)
            for i in range(175):
                self.assertEqual(unpack_from("<i", after, start+512+4*i)[0], case.sums[i])
                self.assertEqual(after[start+1280+i], case.quantized[i] & 255)
            for lo, hi in ((512, 1212), (1280, 1455)):
                copy[start+lo:start+hi] = after[start+lo:start+hi]
            for lo, hi in ((44, 64), (253, 256), (391, 512), (1212, 1280), (1455, 2048)):
                self.assertTrue(all(before[start+lo:start+hi]))
        self.assertEqual(copy, after)
        archive = Path(__file__).with_name("layout.json")
        self.assertEqual(json.loads(archive.read_bytes()), spec.report())

    def test_reuse(self):
        valid = [1, 2, 3, 4, 5, 6, 7]
        spec.ownership(*valid)
        for i in range(1, 7):
            with self.assertRaisesRegex(ValueError, "premature"):
                spec.ownership(*(valid[:i] + [valid[i-1]-1] + valid[i+1:]))
