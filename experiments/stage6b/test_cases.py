"""Coverage and ordering guards for the hand-written 6b traces."""
import json
import unittest

from .cases import CASES, CLOCKS


class Traces(unittest.TestCase):
    def test_inventory(self):
        expected = {
            "rising": 16, "falling": 16, "both": 16, "high": 8, "low": 8,
            "phases": 9, "level": 59, "async_high": 9, "async_low": 10,
            "level_reversed": 59,
        }
        self.assertEqual([case.name for case in CASES], list(expected))
        self.assertEqual({case.source for case in CASES[:7]}, set(CLOCKS.glob("*.xdl")))
        for case in CASES:
            with self.subTest(name=case.name):
                self.assertIn(f"module {case.top}(", case.source.read_text())
                self.assertEqual(len(case.events), expected[case.name])
                for pins, outputs in case.events:
                    self.assertEqual(tuple(pins), case.inputs)
                    self.assertEqual(tuple(outputs), case.outputs)
                    self.assertLessEqual(set(pins.values()), {0, 1})
                    self.assertLessEqual(set(outputs.values()), {0, 1, None})

    def test_no_setup_races(self):
        for case in CASES:
            for (old, _), (new, _) in zip(case.events, case.events[1:]):
                changes = {name for name in old if old[name] != new[name]}
                controls = {name for name in changes if name.startswith("clk") or name == "gate"}
                self.assertTrue(changes, case.name)
                if controls:
                    self.assertEqual(changes, controls, case.name)

    def test_bridge(self):
        events = CASES[6].events
        self.assertEqual(CASES[-1].events, events)
        self.assertEqual(
            [json.loads(line) for line in (CLOCKS / "level.jsonl").read_text().splitlines()],
            [{"inputs": pins, "expect": expected} for pins, expected in events],
        )
        self.assertEqual(
            [(pins["clk_src"], pins["clk_dst"]) for pins, _ in events[15:17]],
            [(0, 1), (1, 0)],
        )
        self.assertEqual([q["seen_out"] for _, q in events[16:21:2]], [1, 1, 0])
        for start in (7, 45):
            falling = events[start:start + 7:2]
            self.assertEqual([pins["clk_dst"] for pins, _ in falling], [0] * 4)
            self.assertEqual([q["seen_out"] for _, q in falling], [0, 0, 0, 1])
