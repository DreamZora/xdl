"""Counterexamples to generated-clock acceptance."""
import unittest

from ..project_manifest.targets import resolve
from . import EXAMPLES, model
from .clocks import relation, verify_events


def timing(period, hz, fall):
    return dict(source="test.xum", clocks=[dict(port="clk", frequency_hz=hz, period_ns=period,
                                               rise_ns="0", fall_ns=fall, sources=[])])


class ClockTests(unittest.TestCase):
    def setUp(self):
        self.target = resolve(EXAMPLES/"xdl.toml")
        self.pll = self.target.primitive.config["pll"]
        self.source = timing("20", "50000000", "10")
        self.sink = timing("5", "200000000", "5/2")

    def test_generated(self):
        pair = relation(self.pll, self.source, self.sink)
        self.assertEqual(pair["generated"]["period_ps"], 5000)
        self.assertEqual(pair["generated"]["pin"], "pll/FAST")

    def test_invalid_settings(self):
        for change, code in ((dict(multiply=0), "E_PARAMETER"), (dict(multiply=9), "E_PARAMETER"),
                             (dict(output_hz=199999999), "E_RATE"), (dict(phase_deg=90), "E_RELATION"),
                             (dict(relation="unknown"), "E_RELATION"),
                             (dict(clock_owner="both"), "E_CLOCK_OWNER")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, code):
                relation(self.pll | change, self.source, self.sink)

    def test_bad_board(self):
        with self.assertRaisesRegex(ValueError, "E_INPUT_CLOCK"):
            relation(self.pll, timing("10", "100000000", "5"), self.sink)
        with self.assertRaisesRegex(ValueError, "E_WAVEFORM"):
            relation(self.pll, self.source, timing("5", "200000000", "2"))
        with self.assertRaisesRegex(ValueError, "E_CLOCK_COUNT"):
            relation(self.pll, self.source | dict(clocks=self.source["clocks"]*2), self.sink)

    def test_no_model(self):
        with self.assertRaisesRegex(ValueError, "E_MODEL"):
            model(self.target, self.pll | dict(model="missing"))

    def test_incomplete_trace(self):
        with self.assertRaisesRegex(ValueError, "E_EVENT"):
            verify_events(["REF 10000", "END 330000"])
