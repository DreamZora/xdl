"""Negative controls for the L0 acceptance harness. No compiler required."""
import json
from pathlib import Path
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch

from . import runner
from .cases import BOARDS, CASES


class CheckTiming(unittest.TestCase):
    def test_pinned_cases(self):
        self.assertEqual(len(runner.inventory()), 22)
        self.assertEqual(sum(bool(c.code) for c in CASES), 12)
        for c in CASES:
            for kind, name, line, col in c.sources:
                text = c.source if name == "input.xum" else BOARDS[name]
                token = "@" if kind == "attribute" else "clock"
                self.assertTrue(text.splitlines()[line-1][col-1:].startswith(token), c.name)
        for invalid in (CASES[:-1], CASES + CASES[:1]):
            with patch.object(runner, "CASES", invalid), self.assertRaises(ValueError):
                runner.inventory()

    def test_missing_binary_never_passes(self):
        report = runner.accept(Path("/nonexistent/xumi"))
        self.assertEqual(report["status"], "tool_error")
        self.assertEqual({r["status"] for r in report["results"]}, {"not_run"})

    def test_merged_clock_and_provenance(self):
        case = next(c for c in CASES if c.name == "merged")
        sources = [dict(kind=k, file=f, line=l, column=c) for k, f, l, c in case.sources]
        clock = dict(port="clk", sources=sources, period_ns="20", rise_ns="0", fall_ns="10",
                     frequency_hz="50000000")
        result = dict(format="xumi-timing-v1", level="L0", module="Blink",
                      parameters=dict(CLK_HZ=50000000, BLINK_HZ=1),
                      clocks=[clock], clock_relations="unverified", exceptions=[],
                      requirements=[dict(port="clk")], unconstrained_clocks=[], sta="not_run")
        good = json.dumps(result)
        runner.verify_report(case, good)
        for bad in (dict(requirements=[]), dict(sta="passed"), dict(clock_relations="synchronous"),
                    dict(exceptions=["false_path"]), dict(clocks=[clock, clock]),
                    dict(clocks=[dict(clock, sources=sources[:-1])]),
                    dict(clocks=[dict(clock, sources=sources[:2] + sources[:1])]),
                    dict(clocks=[dict(clock, fall_ns="9")]),
                    dict(parameters=dict(CLK_HZ=50000000, BLINK_HZ=True))):
            with self.assertRaises(ValueError):
                runner.verify_report(case, json.dumps(result | bad))
        with self.assertRaises(ValueError):
            runner.verify_report(case, good.replace('"20"', '"10", "period_ns":"20"'))

    def test_conflict_needs_both_origins_and_values(self):
        case = next(c for c in CASES if c.name == "attribute_conflict")
        stderr = "input.xum:2:19: E_TIMING_CONFLICT: Blink.clk 20ns vs 10ns at board100.xumt:2:5"

        def check(rc=1, out="", error=stderr):
            runner.verify_error(case, CompletedProcess([], rc, out, error))

        check()
        for bad in (dict(rc=0), dict(rc=-1), dict(out="{}"), dict(error=stderr[:-1]),
                    dict(error=stderr.replace("20ns", "10ns")), dict(error="E_TIMING_CONFLICT:")):
            with self.assertRaises(ValueError):
                check(**bad)

    def test_hardware_comparison_only_strips_source_spans(self):
        graph = dict(module="Blink", domains=dict(default=dict(clock="clk")),
                     signals=dict(count=dict(width=25)), nodes=[dict(at=dict(line=4), value=0)])
        original = runner.hardware(json.dumps(graph))
        graph["nodes"][0]["at"]["line"] += 1
        self.assertEqual(original, runner.hardware(json.dumps(graph)))
        graph["nodes"][0]["value"] = 1
        self.assertNotEqual(original, runner.hardware(json.dumps(graph)))
