"""Retain exact inputs, old binding regressions, failed arguments and aggregate peaks."""
from copy import deepcopy
import json
import unittest

from ..stage83legacy import read
from ..stage87mixed.__main__ import TOOLS
from ..stage87mixed.report import verify_controls
from . import HERE
from .arguments import verify
from .bindings import review
from .probe import summarize
from .report import SECOND, report, tools


class Bounded(unittest.TestCase):
    def test_high_water_and_old_decreases_are_independent(self):
        old = review(read(HERE / "bindings.json"))
        new = review(read(SECOND / "bindings.json"), SECOND)
        self.assertEqual(len(old["decreases"]), 9)
        self.assertEqual(new["decreases"], [])
        def count(data):
            return sum(v["risk"] for group in data["points"].values() for v in group.values())
        self.assertEqual((count(old), count(new)), (12, 0))
        self.assertEqual(old["points"]["32768"]["swap"]["kib"]["fast"], 23100)
        self.assertEqual(new["points"]["32768"]["swap"]["kib"]["fast"], 11872)
        with self.assertRaisesRegex(ValueError, "programs"):
            review(read(SECOND / "bindings.json"))

    def test_mixed_explicit_defaults_and_missing_key(self):
        data = read(SECOND / "edges.json.gz")
        verify(data)
        replies = list(map(json.loads, data["arguments"]))
        self.assertEqual([i for i, r in enumerate(replies) if not r["ok"]], [9, 11])
        self.assertEqual(replies[6]["trace"][0]["after"], dict(y=5, z=8))
        self.assertEqual(replies[12]["trace"][0]["after"], dict(y=5, z=7))
        self.assertEqual(replies[13]["trace"][0]["after"], dict(y=4, z=8))
        wrong = deepcopy(data)
        wrong["arguments"][6] = wrong["arguments"][5]
        with self.assertRaisesRegex(ValueError, "wrong parameter"):
            verify(wrong)

    def test_distinct_identities_same_diagnostics(self):
        self.assertEqual(len({item["fast"] for item in (TOOLS, tools(), tools(SECOND))}), 3)
        with self.assertRaisesRegex(ValueError, "wrong program"):
            verify_controls(dict(tools=tools(SECOND)))
        first = read(HERE / "builds.json")["builds"]
        new = read(SECOND / "builds.json")["builds"]
        for key in ("probe", "decode_probe", "original"):
            self.assertEqual(first[key], new[key])
        measured = summarize(read(SECOND / "probe.json.gz"), SECOND)
        self.assertEqual(measured["requests"], 4500)
        self.assertEqual(measured["processes"], 1800)

    def test_formal_bounded_window(self):
        result = report()
        self.assertEqual(result["samples_sha256"],
                         "957aeb2f81a36fc04c0ae02ff47be3506af76cc0f7eeb92a02d3e6b578c97853")
        self.assertEqual(result["matched_observations"], 88381368)
        self.assertEqual(result["timed_requests"], 21420)
        self.assertEqual(result["decision"],
                         dict(trial_pass=True, long_not_confirmed=[], risks=[]))
        self.assertEqual(result["risks"]["first_only"],
                         [["10", "mixed", "cold", "tail"], ["12", "pipe", "cold", "tail"]])
        places = [row for cases in result["windows"].values()
                  for steps in cases.values() for row in steps.values()]
        self.assertEqual(len(places), 70)
        self.assertTrue(all(not p["tail"]["risk"] and not p["peak"]["risk"] for p in places))
        for metric in ("wall", "cpu"):
            self.assertEqual(sum(p[metric]["faster"] for p in places if metric in p), 20)
