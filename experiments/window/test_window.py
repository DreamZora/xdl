import hashlib
import json
import unittest

from .oracle import CASES, Case, coverage, model, stimuli


class WindowTests(unittest.TestCase):
    def test_reference_rasters(self):
        digest = hashlib.sha256()
        for case in CASES:
            rows = list(model(case, stimuli(case)))
            digest.update(json.dumps([case.params, rows], sort_keys=True, separators=(",", ":")).encode())
            stats = coverage(case, rows)
            size = (case.width - 2) * (case.height - 2)
            self.assertEqual(stats["delivered"], 6 * size - 1)
            self.assertEqual(stats["cancelled"], 2)
        self.assertEqual(digest.hexdigest(), "47a31bf9d738a4e98b1cdcc26e36f16fe260bfa6cb0f16a3f3184f9005de1ad9")

    def test_first_and_last(self):
        case = Case()
        rows = list(model(case, stimuli(case)))
        self.assertFalse(rows[20]["after"]["valid_out"]["value"])
        self.assertEqual(rows[21]["after"]["pixels"]["value"].to_bytes(9, "little"),
                         bytes([1, 2, 3, 10, 11, 12, 19, 20, 21]))
        self.assertEqual(rows[63]["after"]["last_out"]["value"], 1)
        self.assertEqual(rows[64]["before"]["last_out"]["value"], 1)
        self.assertEqual(rows[64]["after"]["valid_out"]["value"], 0)
        self.assertEqual(rows[127]["after"]["left"]["value"], 6)
        self.assertEqual(rows[127]["after"]["ready_in"]["value"], 0)

    def test_blocked_input_cannot_change(self):
        case = Case()
        pins = list(stimuli(case))
        pins[128]["pixel"] ^= 1
        with self.assertRaisesRegex(ValueError, "129: source changed"):
            list(model(case, pins))

    def test_output_must_hold_and_drain(self):
        case = Case()
        rows = list(model(case, stimuli(case)))
        with self.assertRaisesRegex(ValueError, "final drain"):
            coverage(case, rows[:-2])
        rows[127]["after"]["left"]["value"] += 1
        with self.assertRaisesRegex(ValueError, "moved"):
            coverage(case, rows)
