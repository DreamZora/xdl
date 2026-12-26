"""CORDIC accuracy, boundaries, rotation direction and cancellation contract."""
from decimal import Decimal
import unittest

from .cordic import ANGLES, INITIAL, LIMIT, STEPS, real_outputs, stages, suite


class CordicOracle(unittest.TestCase):
    def test_angle_table_and_gain(self):
        self.assertEqual(INITIAL, 636751)
        self.assertEqual(ANGLES, (2097152, 1238021, 654136, 332050, 166669, 83416, 41718,
                                  20860, 10430, 5215, 2608, 1304, 652, 326, 163, 81))

    def test_signed_phase_and_mathematical_reference(self):
        for p, target in ((0, (1, 0)), (16384, (0, 1)), (-16384, (0, -1)), (32768, (-1, 0))):
            for actual, unit in zip(real_outputs(p), target):
                self.assertLess(abs(actual - unit*16384), Decimal("1e-50"))
        self.assertEqual(real_outputs(-1), real_outputs(65535))
        self.assertEqual(tuple(stages(-1)), tuple(stages(65535)))
        self.assertLess(real_outputs(-1)[1], 0)
        self.assertEqual(LIMIT, 2)

    def test_first_rotations(self):
        self.assertEqual(tuple(stages(0))[:3],
                         ((636751, 0, 0), (636751, 636751, -2097152),
                          (955126, 318376, -859131)))
        self.assertEqual(tuple(stages(49152))[0], (0, -636751, 0))

    def test_timing_and_reset(self):
        rows, info = suite()
        self.assertEqual(len(rows), 5245)
        self.assertEqual((info["accepted"], info["completions"], info["resets"]), (301, 298, 5))
        self.assertEqual(info["distinct_phases"], 297)
        launch = None
        complete = set()
        for i, (pins, after, old) in enumerate(rows):
            if pins["rst"]:
                launch = None
                self.assertEqual(after["dbg_step"], 16)
                self.assertEqual(after["dbg_x"] | after["dbg_y"] | after["dbg_z"], 0)
            elif pins["valid_in"] and old["ready_in"]:
                self.assertIsNone(launch)
                launch = i
                self.assertEqual(after["dbg_step"], 0)
            if after["valid_out"]:
                self.assertIsNotNone(launch)
                self.assertEqual(i - launch, STEPS)
                complete.add(rows[launch][0]["phase"])
                launch = None
            else:
                self.assertEqual(after["cosine"] | after["sine"], 0)
        self.assertIsNone(launch)
        for boundary in range(0, 65536, 16384):
            self.assertTrue({(boundary+d) % 65536 for d in (-1, 0, 1)} <= complete)
