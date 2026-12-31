"""Negative controls for the event harness, independent of Rust and EDA tools."""

from dataclasses import replace
import json
from pathlib import Path
from subprocess import CompletedProcess
from unittest import TestCase
from unittest.mock import patch

from . import runner
from .cases import CASES


def transcript(case):
    lines = [json.dumps(dict(event=i, after=after))
             for i, (_, after) in enumerate(case.events, 1)]
    n = len(lines)
    return lines + [json.dumps(dict(engine="interpreter", status="ok", events=n, checked=n))]


class RunnerTests(TestCase):
    def test_required_jobs_and_missing_binary(self):
        report = runner.accept(Path("/nonexistent/xumi"))
        self.assertEqual(report["status"], "tool_error")
        self.assertEqual(len(report["results"]), 38)
        self.assertEqual({row["status"] for row in report["results"]}, {"not_run"})
        first = CASES[0]
        short = replace(first, events=first.events[:6])
        swapped = replace(first, events=first.events[::-1])
        for cases in (CASES[1:], CASES + CASES[:1], (short, *CASES[1:]), (swapped, *CASES[1:])):
            with patch.object(runner, "CASES", cases), self.assertRaises(ValueError):
                list(runner.jobs())

    def test_missing_or_counterfeit_sample(self):
        case = CASES[0]
        lines = transcript(case)

        def check(text):
            runner.verify_sim(case, CompletedProcess([], 0, text, ""), True, False)

        text = "\n".join(lines)
        check(text)
        for bad in (lines[-1], "\n".join(lines[:-1]), text.replace("null", "0"),
                    text.replace('"q": 0', '"q": false'), text.replace('"q": 1', '"q": 0, "q": 1'),
                    text.replace('"event": 1,', '"event": 2,')):
            with self.assertRaises(ValueError):
                check(bad)

    def test_fault_requires_exact_first_failure(self):
        case = CASES[0]
        prefix = "\n".join(transcript(case)[:4])
        detail = 'input.xum:7:19: E_MISMATCH: event 5 signal=q expected=1 actual=0 inputs='
        message = detail + json.dumps(case.events[4][0])

        def check(rc=1, out=prefix, err=message):
            runner.verify_sim(case, CompletedProcess([], rc, out, err), True, True)

        check()
        for bad in (dict(rc=-1), dict(out=""), dict(err=message.replace("7:19", "1:1")),
                    dict(err=message.replace("event 5", "event 4")), dict(err=detail + "{}")):
            with self.assertRaises(ValueError):
                check(**bad)

    def test_rtl_known_unknown_and_first_fault(self):
        case = CASES[0]
        text = "".join(f"{i} {bit}\n" for i, bit in enumerate("x000111111111100", 1)) + "DONE\n"
        runner.verify_rtl(case, text, False)
        runner.verify_rtl(case, text.replace("5 1", "5 0"), True)
        for bad, fault in ((text, True), (text.replace("DONE", "PASS"), False),
                           (text.replace("x", "z"), False), (text.replace("x", "0"), False),
                           (text.replace("5 1", "5 x"), True), (text.replace("6 1", "6 0"), True)):
            with self.assertRaises(ValueError):
                runner.verify_rtl(case, bad, fault)
