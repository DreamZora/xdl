"""Regression checks for missing, malformed and misleading interpreter results."""

from dataclasses import replace
import json
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import __main__ as cli
from . import oracle


class OracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = oracle.load_cases()
        cls.blink = next(c for c in cls.cases if c.top == "Blink" and c.params.get("CLK_HZ") == 18)
        cls.fifo = next(c for c in cls.cases if c.top == "Fifo2" and not c.params)

    def test_inventory(self):
        self.assertEqual(len(self.cases), 37)
        self.assertEqual(len({c.top for c in self.cases}), 14)
        self.assertEqual(sum(len(c.vectors) for c in self.cases[:-1]), 3746)
        wide = self.cases[-1]
        self.assertEqual((wide.top, wide.params, len(wide.vectors)), ("Adder", {"W": 65}, 50))
        self.assertEqual(json.loads(oracle.vectors_text(wide).splitlines()[18])["inputs"]["b"],
                         2**65 - 1)
        self.assertEqual(sum(len(c.vectors)-1 for c in self.cases if "rst" in c.vectors[0][0]), 3256)
        self.assertEqual(sum(len(c.vectors)-1 for c in self.cases if len(c.vectors[0]) == 3), 1146)

    def test_stimulus_drift_with_unchanged_count(self):
        cases = list(oracle.suite.cases(("next",)))
        cases[0][2][0][1]["valid"] ^= 1
        with patch.object(oracle.suite, "cases", return_value=cases):
            with self.assertRaisesRegex(ValueError, "vector drift"):
                oracle.load_cases()

    def test_current_input_can_change_handshake_before_edge(self):
        lines = [json.loads(s) for s in oracle.vectors_text(self.fifo).splitlines()]
        self.assertNotIn("before", lines[0])
        self.assertEqual(lines[5]["expect"]["ready_in"], 0)
        self.assertEqual(lines[6]["before"]["ready_in"], 1)
        self.assertNotEqual(lines[6]["before"]["data_out"], lines[6]["expect"]["data_out"])

    def test_first_reset_unknown_then_previous_register_visible(self):
        c = replace(self.blink, vectors=self.blink.vectors[:2])
        trace = ('{"sample":1,"before":null,"after":{"led":0}}\n'
                 '{"sample":2,"before":{"led":0},"after":{"led":0}}\n'
                 '{"engine":"interpreter","status":"ok","samples":2,"checked":2}\n')
        oracle.verify_trace(c, trace)
        for old, new in [
            ('"led":0', '"led":false'), ('"led":0', '"led":1,"led":0'),
            ('"sample":2', '"sample":1'), ('"checked":2', '"checked":0'),
            ('"before":null', '"before":{"led":0}'), ('"before":{"led":0}', '"before":null'),
            ('"interpreter"', '"fallback"'), ('"status":"ok"', '"status":"error"'),
        ]:
            with self.subTest(change=new), self.assertRaises(ValueError):
                oracle.verify_trace(c, trace.replace(old, new, 1))
        for truncated in ("", trace.splitlines()[0], trace + trace):
            with self.assertRaises(ValueError):
                oracle.verify_trace(c, truncated)

    def test_inputs_only_never_provides_expected_or_pre_edge_outputs(self):
        rows = oracle.vectors_text(self.fifo, checks=False).splitlines()
        self.assertEqual(len(rows), 192)
        for row, (inputs, *_) in zip(rows, self.fifo.vectors):
            self.assertEqual(json.loads(row), {"inputs": inputs})
        c = replace(self.blink, vectors=self.blink.vectors[:1])
        trace = ('{"sample":1,"before":null,"after":{"led":0}}\n'
                 '{"engine":"interpreter","status":"ok","samples":1,"checked":0}\n')
        oracle.verify_trace(c, trace, checks=False)
        with self.assertRaises(ValueError):
            oracle.verify_trace(c, trace)
        with self.assertRaises(ValueError):
            oracle.verify_trace(c, trace.replace('"led":0', '"led":1'), checks=False)

    def test_fault_requires_first_wrong_phase_location_input_and_exit(self):
        message = ('input.xum:21:26: E_MISMATCH: sample 7 phase=before signal=ready_in '
                   'expected=1 actual=0 inputs={"ready_out":1,"valid_in":1,"data_in":52,"rst":0}')
        trace = "".join(json.dumps(dict(sample=i+1, before=old if i else None, after=new)) + "\n"
                        for i, (_, new, old) in enumerate(self.fifo.vectors[:6]))
        proc = CompletedProcess([], 1, trace, message)
        self.assertIn("sample 7", oracle.verify_fault(self.fifo, proc))
        for old, new in [("21:26", "1:1"), ("phase=before", "phase=after"), ("7", "17"),
                         ("actual=0", "actual=1"), ("52", "35")]:
            with self.subTest(new=new), self.assertRaises(ValueError):
                oracle.verify_fault(self.fifo, CompletedProcess([], 1, trace, message.replace(old, new)))
        for code, stdout in ((0, trace), (-9, trace), (101, trace), (124, trace),
                             (1, ""), (1, trace + '{"status":"ok"}')):
            with self.assertRaises(ValueError):
                oracle.verify_fault(self.fifo, CompletedProcess([], code, stdout, message))

    def test_missing_compiler_leaves_all_jobs_unrun(self):
        with TemporaryDirectory() as work:
            report = cli.run(Path(work) / "missing")
        self.assertEqual(report["status"], "tool_error")
        self.assertEqual([r["status"] for r in report["results"]], ["not_run"] * 40)

    def test_tool_timeout_is_never_a_successful_fault(self):
        with patch.object(cli, "invoke", side_effect=TimeoutExpired("xumi", 1)):
            report = cli.run(Path(sys.executable))
        self.assertEqual(report["status"], "failed")
        self.assertEqual([r["status"] for r in report["results"]], ["timeout"] * 40)
