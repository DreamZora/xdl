"""Recalculate both windows and reject stale behavior, lifetimes and memory samples."""
from collections import Counter
from copy import deepcopy
import unittest

from ..stage90reuse import ROUNDS, digest
from ..stage90reuse.review import read
from . import BLOCKS, HERE, MODES, STEPS, expected, schedule
from .review import check_switch, functional, memory, paired, review

ARCHIVE = HERE / "rc2"
COUNT = BLOCKS * ROUNDS


class Resident(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = read(ARCHIVE)

    def setUp(self):
        self.window = deepcopy(self.raw[0])

    def test_complete(self):
        self.assertEqual([digest(ARCHIVE / f"window{i}.json.gz") for i in (1, 2)],
                         ["c9cdc4e58584ed6811e870db2fc2dcb524dc892602983c42ff1425b1f08a48a1",
                          "357f62ef4634378db826c5abc922540ea4fec258378420d2dc9e88b0d3d5f943"])
        result = review(self.raw)
        self.assertEqual(result["stops"], [])
        self.assertEqual(result["repeated_memory_risk"], dict(A=[], R=[], P=["private"]))
        for case in result["windows"]:
            self.assertGreater(case["memory"]["extra_kib"], 0)

    def test_balanced_and_reversed(self):
        rows, other = (list(schedule(index, COUNT)) for index in (0, 1))
        for pos in range(3):
            self.assertEqual(other[2-pos::3], rows[pos::3])
            self.assertEqual(Counter(k for k, _ in rows[pos::3]), {k: COUNT for k in MODES})
            for step in STEPS:
                self.assertEqual(sorted(Counter(k for k, s in rows[pos::3] if s == step).values()),
                                 [134, 135, 135])

    def test_first_visible_difference(self):
        old, new = expected("restore"), expected("strict")
        self.assertEqual(old[0], new[0])
        self.assertEqual([steps[1]["after"]["record_out"] for steps in (old, new)], [288, 0])
        self.assertEqual([steps[1]["after"]["ready_in"] for steps in (old, new)], [0, 1])
        row = next(r for r in self.window["samples"] if r[1] == "strict")
        row[-1] = next(r[-1] for r in self.window["samples"] if r[1] == "restore")
        with self.assertRaisesRegex(ValueError, "unverified replay"):
            functional(self.window, 0, COUNT)

    def test_stale_project(self):
        switch = self.window["switch"]
        switch["log"][4]["trace"] = switch["log"][0]["trace"]
        with self.assertRaisesRegex(ValueError, "stale project"):
            check_switch(switch)

    def test_response_after_idle(self):
        self.window["wake"].pop()
        with self.assertRaisesRegex(ValueError, "edit order"):
            functional(self.window, 0, COUNT)

    def test_first_error_not_empty_publish(self):
        self.window["samples"][0][2] = None
        with self.assertRaisesRegex(ValueError, "first error"):
            functional(self.window, 0, COUNT)

    def test_pid_and_fault(self):
        p = self.window["sessions"]["P"]
        p["events"][-1][1] = p["events"][0][1]
        with self.assertRaisesRegex(ValueError, "PID"):
            functional(self.window, 0, COUNT)
        p["events"][-1][1] = p["events"][-2][1]
        p["failure"]["code"] = "E_NAME"
        with self.assertRaisesRegex(ValueError, "process failure"):
            functional(self.window, 0, COUNT)

    def test_idle_too_short_or_child_absent(self):
        row = self.window["memory"][-1]
        end, row["ns"] = row["ns"], self.window["memory"][BLOCKS]["ns"] + 59 * 10**9
        with self.assertRaisesRegex(ValueError, "idle interval"):
            memory(self.window)
        row["ns"] = end
        row["processes"]["P"].pop()
        with self.assertRaisesRegex(ValueError, "wrong resident"):
            memory(self.window)

    def test_growth_and_wakeup(self):
        for row in self.window["memory"][BLOCKS:]:
            child = row["processes"]["P"][1]
            for key in ("Private_Dirty", "Pss", "Rss"):
                child[key] += 10000
            child["fds"] += 1
        self.window["memory"][-1]["processes"]["P"][1]["ticks"] += 1
        self.assertEqual(memory(self.window)["services"]["P"]["risks"],
                         ["private", "ticks", "fds"])

    def test_gain_requires_eighty_percent(self):
        seen = 0
        for row in self.window["samples"]:
            if row[1] == "strict":
                p = row[0] == "P"
                row[4] = 100 if not p else (75 if seen < 323 else 100)
                seen += p
        stats = paired(self.window["samples"])["strict"]
        self.assertEqual(stats["faster"], 323)
        self.assertFalse(stats["gain"])
