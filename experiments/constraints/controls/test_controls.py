"""Offline checks on the committed observations and malformed STA reports."""
import json
from pathlib import Path
import tempfile
import unittest

from .__main__ import SCENES, SKIPPED, libraries, validate
from .build import HERE, SOURCE, digest
from .sta import ALL, GATE, PULSES, RESET, check_model, parse


MAPPING = {"held[0]": "g2", "held[1]": "g3", "enable": "g1"}
REPORT = """c                        10.00        0.00      5.00
CHECK enable:fall:hold
Startpoint: enable (input port clocked by c)
Endpoint: g1 (rising clock gating-check end-point clocked by c)
Path Type: min
v enable (in)
v g1/GATE (sg13g2_lgcp_1)
^ g1/CLK (sg13g2_lgcp_1)
library hold time
2.020296   slack (MET)
CHECK enable:fall:setup
No paths found.
CHECK enable:rise:hold
No paths found.
CHECK enable:rise:setup
No paths found.
CHECK held[0]:recovery
No paths found.
CHECK held[0]:removal
No paths found.
CHECK held[1]:recovery
No paths found.
CHECK held[1]:removal
No paths found.
PULSES
g2/CLK (high) 0.750000 0.228448 -0.521552 (VIOLATED)
END
"""


class Controls(unittest.TestCase):
    def test_saved_corners(self):
        saved = json.loads((HERE/"results.json").read_text())
        self.assertEqual(saved["source"], digest(SOURCE))
        self.assertEqual(saved["boards"]["base"], digest(HERE/"board.xumt"))
        self.assertEqual(len(saved["corners"]), 3)
        self.assertEqual((len(RESET), len(GATE), len(PULSES), len(ALL)), (4, 4, 6, 14))
        for corner in saved["corners"].values():
            self.assertEqual(set(corner["reports"]), set(SCENES))
            slacks = corner["slack_ns"]
            for scene in SCENES:
                values = slacks["base"] | slacks[scene]
                for key in SKIPPED.get(scene, set()):
                    values.pop(key)
                actual = validate(scene, values, slacks["base"])
                self.assertEqual(actual, saved["checks"][scene])

    def test_partial_log_is_not_coverage(self):
        partial = parse(REPORT, MAPPING, "base")
        self.assertEqual(partial, {"enable:fall:hold": 2.020296, "held[0]:high": -0.521552})
        with self.assertRaisesRegex(ValueError, "E_CTRL_COVERAGE"):
            validate("base", partial, partial)

    def test_malformed_or_stale_reports(self):
        changes = [("5.00", "9.75"), ("v enable", "^ enable"), ("v g1/GATE", "v g2/GATE"),
                   ("^ g1/CLK", "^ g2/CLK"), ("library hold", "library setup"),
                   ("rising clock", "falling clock"), ("VIOLATED", "MET"),
                   ("0.750000", "1.250000"), ("0.228448", "1.228448"),
                   ("END", REPORT.split("PULSES")[1]), ("END", ""), ("END", "Warning: x\nEND")]
        for original, new in changes:
            with self.subTest(original=original), self.assertRaisesRegex(ValueError, "E_CTRL_"):
                parse(REPORT.replace(original, new), MAPPING, "base")

    def test_status_and_delta_independent(self):
        base = {key: 2 for key in ALL}
        with self.assertRaisesRegex(ValueError, "E_CTRL_STATUS"):
            validate("gate", base, base)
        signs_only = base | {key: -1 for key in GATE}
        with self.assertRaisesRegex(ValueError, "E_CTRL_DELTA"):
            validate("gate", signs_only, base)

    def test_missing_input_or_model(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(ValueError, "E_CTRL_MODEL"):
            libraries(Path(folder))
        with self.assertRaisesRegex(ValueError, "E_CTRL_MODEL: .*CLK min_pulse_width"):
            check_model("")
