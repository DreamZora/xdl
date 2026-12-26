import unittest

from . import ROOT, check
from .quant import Quantizer, fir_fragments, fixed_variant


class Quantization(unittest.TestCase):
    def test_reconstruct(self):
        self.assertEqual(check(fir_fragments()), {"dsp/Fir5": 7})

    def test_limits(self):
        q = Quantizer(17, 7, 8, -65536, 65471)
        self.assertEqual(q.kept, 10)
        self.assertEqual(q.saturate("x", "let y")[-1],
                         "let y = fits ? slice(x, 7, 0) : bit_at(x, 9) ? ((slice(x, 7, 0) & 0) | 128) : 127")
        for high in (65472, 65535):
            with self.assertRaisesRegex(ValueError, "rounded value may exceed"):
                Quantizer(17, 7, 8, -65536, high)
        for dims in ((17, 1, 8), (17, 7, 10), (17, 15, 8)):
            with self.assertRaisesRegex(ValueError, "expected integer"):
                Quantizer(*dims, -1, 1)

    def test_one_edit(self):
        original = (ROOT / "examples/dsp/FixedPipe.xdl").read_text().splitlines()
        for policy, start, end, size in (("nearest", 29, 34, 4), ("saturate", 37, 40, 3)):
            new = fixed_variant(policy).splitlines()
            self.assertEqual(new[:start-1], original[:start-1])
            self.assertEqual(new[start-1+size:], original[end:])
        with self.assertRaises(ValueError):
            fixed_variant("both")
