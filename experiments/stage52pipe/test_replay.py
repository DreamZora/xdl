"""Offline replay of the independent arithmetic oracle and routed endpoint audit."""
from copy import deepcopy
import json
import unittest

from . import BASE, LATENCY, PREFIX, SAMPLES, trace
from .__main__ import load
from .check import timing
from ..stage51timing.__main__ import CLOCK, EDGE
from ..stage46h.device import vectors


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.reports = load()

    def test_contiguous_products_and_reset(self):
        for mode in (1, 2):
            rows = list(trace(mode))
            self.assertEqual(len(rows), SAMPLES)
            self.assertEqual(LATENCY, 3)
            self.assertEqual([i for i, row in enumerate(rows) if row[0]], [0, 1, 7, 8])
            # Three nonzero results in flight at reset must never escape.
            self.assertEqual([row[-1] for row in rows[:12]],
                             [0]*5+[21, 65025 if mode == 1 else 1]+[0]*5)
            base = len(PREFIX)
            ids = [a*256+b for rst, a, b, _ in rows[base:-LATENCY]]
            self.assertEqual(sorted(ids), list(range(65536)))
            oracle = [int(s, 16) for s in vectors(mode == 2).splitlines()]
            self.assertEqual([row[-1] for row in rows[base+LATENCY:]], [oracle[i] for i in ids])

    def test_budget_and_cost(self):
        old = json.loads(BASE.read_bytes())
        for op, old_op in (("unsigned", "umul"), ("signed", "smul")):
            for fmt, option in (("rtlil", "soft"), ("gates", "dsp")):
                before = old["cases"][f"{old_op}/{fmt}/{option}"]
                row = self.data["cases"][f"rows/{op}/{fmt}"]
                self.assertEqual(before["timing"]["status"], "fail")
                self.assertEqual(row["timing"]["status"], "pass")
                self.assertEqual(row["timing"]["timed_registers"], 72)
                self.assertGreater(row["used"]["ICESTORM_LC"], before["used"]["ICESTORM_LC"])
                self.assertGreater(row["timing"]["slack_ps"], 0)

    def test_missing_endpoints_and_loose_budgets(self):
        name = "rows/signed/gates"
        row = self.data["cases"][name]
        for fault in ("data", "reset", "constraint", "clock", "delay", "constant"):
            report = deepcopy(self.reports[name])
            constants = row["constant_data"].copy()
            if fault in ("data", "reset"):
                def match(line, pin):
                    if fault == "data":
                        return line["event"] == pin["event"] == EDGE
                    return pin["port"] == "SR"
                line, pin = next((a, p) for a in report["detailed_net_timings"]
                                 for p in a["endpoints"] if match(a, p))
                line["endpoints"].remove(pin)
            if fault == "constraint":
                report["fmax"][CLOCK]["constraint"] = 25
            if fault == "clock":
                report["fmax"] = {}
            if fault == "delay":
                report["fmax"][CLOCK]["achieved"] += 1
            if fault == "constant":
                constants.popitem()
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                timing(report, row["mapped"]["SB_DFFSR"], constants)
