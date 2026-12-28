import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .__main__ import HERE, first, generate
from .reference import LEVELS, marked, replay, stimulus


class CaptureTest(unittest.TestCase):
    def test_seal(self):
        with TemporaryDirectory() as tmp:
            report = generate(Path(tmp))
            self.assertEqual(report, json.loads((HERE/"seal.json").read_text()))
            self.assertEqual(report["events"], 2544)
            for name, wraps in (("initial", (4, 7)), ("modified", (3, 2))):
                row = report[name]
                self.assertEqual((row["accepted"], row["delivered"], row["canceled"]), (196, 192, 4))
                c = row["cover"]
                self.assertEqual((c["hits_wrap"], c["total_wrap"]), wraps)
                self.assertEqual((c["simultaneous_transfer"], c["reset_full"]), (65, 1))
                self.assertTrue(all(c[k] for k in ("blocked_source", "blocked_sink", "reset_visible")))
                self.assertEqual(row["final"]["pending"], 0)

    def test_hysteresis_and_transactions(self):
        pins = stimulus()
        for modified in (False, True):
            states, log = replay(pins, modified)
            self.assertEqual([k for k, _, _ in log.delivered], list(range(16))*12)
            self.assertEqual([v for _, v, _ in log.delivered], list(LEVELS)*12)
            # Independent forward pass over the actual accepted and delivered sequence.
            armed = True
            for _, value, tag in log.delivered:
                self.assertEqual(tag, int(armed and value >= 160))
                if value >= 160:
                    armed = False
                if value <= (96 if modified else 159):
                    armed = True
            for i, state in enumerate(states):
                if not pins[i]["rst_n"]:
                    self.assertFalse(any(state.values()))
                if not state["pending"]:
                    self.assertFalse(state["head_id"] or state["level"] or state["crossed"])
                if i and pins[i]["rst_n"] and pins[i-1]["offer"]:
                    # A new offer may replace the old one only after a handshake.
                    taken = i > 1 and pins[i-1]["sample_clk"] and not pins[i-2]["sample_clk"] and states[i-2]["space"]
                    if not taken:
                        self.assertEqual((pins[i]["offer"], pins[i]["amplitude"]), (1, pins[i-1]["amplitude"]))
            with self.assertRaisesRegex(ValueError, "length"):
                first(states, states[:-1])
        self.assertEqual(marked([160, 97, 160], False), 1)
        self.assertEqual(marked([160, 97, 160], True), 0)
        self.assertEqual(marked([160, 96, 160], True), 1)
