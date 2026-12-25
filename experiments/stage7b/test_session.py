"""Catch stale timing, unwanted rebuilds and artifacts leaked by failed edits."""

import json
import subprocess
import unittest

from ..stage7a.session import BASE
from .session import check_output, check_reply, unchanged


class SessionTests(unittest.TestCase):
    def test_split_caches(self):
        timing = {"io_budgets": [{"min_ns": "-3/10"}]}
        warm = dict(ok=True, top="Pair", rebuilt=[], reused=sorted(BASE),
                    timing=timing, timing_rebound=True)
        cold = subprocess.CompletedProcess([], 0, json.dumps(timing), "")
        check_reply(warm, cold, "timing", {}, set(), True)
        for wrong in (dict(timing={}), dict(timing_rebound=1), dict(timing_rebound=False),
                      dict(rebuilt=["Pair"], reused=sorted(BASE - {"Pair"}))):
            with self.assertRaises(ValueError):
                check_reply(warm | wrong, cold, "timing", {}, set(), True)

    def test_moved_width_and_board_delay(self):
        budget = dict(port="a", width=8, min_ns="-3/10", max_ns="17/10")
        row = dict(timing=dict(io_budgets=[budget]))
        check_output(row, "17/10")
        for maximum, width in (("17/10", 16), ("8/5", 8)):
            with self.assertRaises(ValueError):
                check_output(row, maximum, width)

    def test_failed_edit(self):
        error = "wide.xdlt:1:24: E_TIMING_CONFLICT: Pair.wide"
        cold = subprocess.CompletedProcess([], 1, "", error + "\n")
        warm = dict(ok=False, error=error)
        check_reply(warm, cold, "timing", {}, None, False, ("Pair.wide",))
        for wrong in (dict(timing={}), dict(sv="rtl"), dict(error=error.replace("wide", "narrow"))):
            with self.assertRaises(ValueError):
                check_reply(warm | wrong, cold, "timing", {}, None, False, ("Pair.wide",))

    def test_unchanged_hardware(self):
        old = dict(timing={}, sv="a", v="b", ir={"top": "Pair"})
        unchanged(old, old | dict(timing={"clocks": []}))
        with self.assertRaises(ValueError):
            unchanged(old, old | dict(v="c"))
