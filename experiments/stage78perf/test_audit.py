import json
from pathlib import Path
import unittest

from . import choose
from .audit import review

HERE = Path(__file__).parent


def quiet():
    sample = dict(load1=.25, processes={}, unreadable=0)
    return dict(available=[0, 1], groups=[[0, 1]],
                windows=[dict(seconds=5.01, samples=[sample.copy() for _ in range(5)],
                              ticks={cpu: dict(total=500, idle=490) for cpu in ("0", "1")})
                         for _ in range(3)])


class Controls(unittest.TestCase):
    def test_quiet(self):
        self.assertEqual(choose(quiet())["cpu"], 0)

    def test_busy_sibling_or_concurrent_build(self):
        env = quiet()
        env["windows"][1]["ticks"]["1"]["idle"] = 450
        self.assertEqual(choose(env)["reasons"], ["core-occupancy"])
        env["windows"][0]["samples"][0]["processes"] = {"cargo": 1}
        self.assertIn("concurrent-tools", choose(env)["reasons"])
        self.assertIsNone(choose(env)["cpu"])

    def test_partial_survey_or_limit_load(self):
        env = quiet()
        env["windows"][1]["samples"][4].update(load1=.5, unreadable=1)
        self.assertEqual(choose(env)["reasons"], ["incomplete-process-survey", "host-load"])
        env["windows"].pop()
        with self.assertRaises(ValueError):
            choose(env)

    def test_recorded_host(self):
        raw = json.loads((HERE/"environment.json").read_bytes())
        self.assertEqual(choose(raw["environment"]), raw["decision"])
        self.assertIsNone(raw["decision"]["cpu"])

    def test_baseline_choice(self):
        raw = review()
        self.assertEqual(json.loads((HERE/"audit.json").read_bytes()), raw)
        self.assertLess(raw["timings"]["r8/session"]["follow"]["repeat"], 0)
        self.assertGreater(raw["timings"]["r8/session"]["follow"]["base"], 0)
        self.assertEqual(raw["timings"]["r6c/four_checked"]["follow"]["slower_than_both"], 6)
