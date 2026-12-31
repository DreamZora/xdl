"""Check each timed response independently, even if both paths agree."""
import json
from pathlib import Path
import subprocess
import unittest

from ..stage7a.session import BASE
from .latency import measure, validate


class LatencyTests(unittest.TestCase):
    def test_both_paths_require_the_edited_budget(self):
        binding = dict(instance="Pair.wide", root_port="clk", sources=[dict(file="wide.xumt")])
        budget = dict(port="a", width=8, min_ns="-3/10", max_ns="17/10")
        report = dict(clock_bindings=[binding], io_budgets=[budget])
        warm = dict(ok=True, top="Pair", rebuilt=[], reused=sorted(BASE),
                    timing_rebound=True, timing=report)
        validate("board", warm=warm)
        validate("board", cold=subprocess.CompletedProcess([], 0, json.dumps(report), ""))
        with self.assertRaises(ValueError):
            validate("board", warm=warm | {"timing_rebound": False})
        budget["max_ns"] = "8/5"
        with self.assertRaises(ValueError):
            validate("board", warm=warm)
        with self.assertRaises(ValueError):
            validate("board", cold=subprocess.CompletedProcess([], 0, json.dumps(report), ""))

    def test_both_paths_require_precise_locations(self):
        diagnostic = "wide.xumt:2:5 E_TIMING_CONFLICT: Pair.wide 20ns vs Pair.xumt:2:5 10ns"
        validate("conflict", warm=dict(ok=False, error=diagnostic))
        validate("conflict", cold=subprocess.CompletedProcess([], 1, "", diagnostic))
        with self.assertRaises(ValueError):
            validate("conflict", warm=dict(ok=False, error=diagnostic, timing={}))
        for token in ("wide.xumt:2:5", "Pair.xumt:2:5", "E_TIMING_CONFLICT", "Pair.wide"):
            wrong = diagnostic.replace(token, "wrong")
            with self.assertRaises(ValueError):
                validate("conflict", warm=dict(ok=False, error=wrong))
            with self.assertRaises(ValueError):
                validate("conflict", cold=subprocess.CompletedProcess([], 1, "", wrong))

    def test_empty_measurement_is_rejected(self):
        with self.assertRaises(ValueError):
            measure(Path("unused"), 0)
