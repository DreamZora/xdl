"""Arithmetic, reset, mutation and archived-input checks without EDA tools."""
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from unittest import TestCase

from .. import fft
from ..baselines.runner import interface
from ..stage6a.oracle import vectors_text


class FftTests(TestCase):
    def test_signed_layout_and_rounding(self):
        pairs = [(-128, 127), (-1, 1), (37, -13), (0, -128)]
        self.assertEqual(fft.pack(pairs), 0x8000F32501FF7F80)
        self.assertEqual(fft.unpack(fft.pack(pairs)), pairs)
        with self.assertRaises(ValueError):
            fft.pack([(0, 128)]*4)
        for x in range(-256, 256):
            whole, half = divmod(abs(x), 2)
            nearest = (whole + (half & whole)) * (-1 if x < 0 else 1)
            self.assertEqual(fft.quantize(x, True), max(-128, min(127, nearest)))
            self.assertEqual(fft.quantize(x, False), max(-128, min(127, x)))

    def test_forward_sign_and_scaled_exact_frames(self):
        # A single positive-frequency input tone is concentrated at bin one.
        tone = [(4, 0), (0, 4), (-4, 0), (0, -4)]
        self.assertEqual(fft.dft(tone), [(0, 0), (16, 0), (0, 0), (0, 0)])
        for signs in product((-4, 4), repeat=8):
            frame = list(zip(signs[::2], signs[1::2]))
            for scale in range(4):
                value, exact = fft.transform(frame, scale)
                self.assertTrue(exact)
                factor = (1, 2, 2, 4)[scale]
                self.assertEqual(fft.unpack(value["spectrum"]),
                                 [(a//factor, b//factor) for a, b in fft.dft(frame)])
                self.assertEqual((value["clip0"], value["clip1"]), (0, 0))

    def test_scaling_boundaries(self):
        # First-stage saturation changes the answer even at the same net shift.
        frame = [(127, 0)]*4
        first, _ = fft.transform(frame, 1)
        second, _ = fft.transform(frame, 2)
        self.assertEqual(first, dict(valid_out=1, spectrum=127, clip0=0, clip1=1))
        self.assertEqual(second, dict(valid_out=1, spectrum=127, clip0=1, clip1=0))
        frame = [(127, 0), (-1, 0), (127, 0), (-1, 0)]
        self.assertEqual(fft.transform(frame, 1)[0]["spectrum"] & 255, 126)
        self.assertEqual(fft.transform(frame, 2)[0]["spectrum"] & 255, 62)
        # Negating -128 in the odd branch would give the wrong sign at bin one.
        odd, _ = fft.transform([(0, 0), (-128, 0), (0, 0), (0, 0)], 0)
        self.assertEqual(fft.unpack(odd["spectrum"])[1], (0, 127))
        self.assertEqual((odd["clip0"], odd["clip1"]), (0, 1))

    def test_pipeline_and_archive(self):
        rows, details = fft.suite()
        for i, (pins, after, before) in enumerate(rows):
            self.assertEqual(before, rows[i-1][1] if i else dict.fromkeys(fft.OUTPUTS, 0))
            expected = not pins["rst"] and i > 0 and rows[i-1][0]["valid_in"] and not rows[i-1][0]["rst"]
            self.assertEqual(after["valid_out"], int(expected))
            if not expected:
                self.assertFalse(any(after.values()))
        self.assertGreater(details["flushed"], 0)
        self.assertTrue(all(s["scaled_positive_overflow"] for s in details["stages"]))
        archive = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertEqual(details, archive["details"])
        vectors = vectors_text(interface(fft, rows))
        self.assertEqual(archive["design"]["vectors_sha256"], sha256(vectors.encode()).hexdigest())
        for path in fft.SOURCES:
            name = Path(path).name
            source = Path(__file__).resolve().parents[2]/path
            self.assertEqual(archive["design"]["mapping"]["sources"][name], sha256(source.read_bytes()).hexdigest())
        self.assertEqual(archive["faults"].keys(), fft.FAULTS.keys())
        for name, (_, _, _, fault) in fft.FAULTS.items():
            recorded = archive["faults"][name]
            self.assertEqual(recorded["first_difference"], list(fault))
            self.assertEqual(set(recorded["hardware"]), {"v", "sv", "rtlil", "gates"})
            for target, result in recorded["hardware"].items():
                self.assertNotEqual(result["sha256"], archive["design"]["hardware"][target]["sha256"])
