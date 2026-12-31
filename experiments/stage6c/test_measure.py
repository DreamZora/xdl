"""Checks for the paired primary-clock measurement, independent of a Rust build."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import measure

RTL = b"module Blink(); endmodule\n"
ERROR = (b"board100.xumt:3:5: E_TIMING_CONFLICT: Blink.clk CLK_HZ=50000000Hz "
         b"vs 100000000Hz input.xum:1:14\n")


def reference(binary, work, mode, args):
    fast = "-P" in args
    if "timing" in args:
        return b"report", 0
    if "sv" in args:
        return RTL, 0
    if "ir" in args:
        params = dict(CLK_HZ=50_000_000, BLINK_HZ=12_500_000 if fast else 1)
        return json.dumps(dict(module="Blink", parameters=params)).encode(), 0
    leds = [0, 0, 1, 1, 0, 0, 1, 0] if fast else [0] * 8
    samples = [dict(sample=i+1, before=dict(led=leds[i-1]) if i else None, after=dict(led=y))
               for i, y in enumerate(leds)]
    samples.append(dict(engine="interpreter", status="ok", samples=8, checked=8))
    return "\n".join(map(json.dumps, samples)).encode(), 0


class MeasureTests(unittest.TestCase):
    def test_conflict_must_be_first_and_identify_the_bad_parameter(self):
        measure.check_conflict(1, b"", ERROR)
        for code, out, err in [(0, b"", ERROR), (-1, b"", ERROR), (1, RTL, ERROR),
                               (1, b"", b"other error\n" + ERROR),
                               (1, b"", ERROR.replace(b"CLK_HZ", b"other"))]:
            with self.assertRaises(ValueError):
                measure.check_conflict(code, out, err)

    @patch.object(measure, "verify_report")
    def test_preflight_catches_changed_outputs_before_timing(self, report):
        with TemporaryDirectory() as tmp:
            with patch.object(measure, "invoke", reference):
                self.assertEqual(measure.preflight(None, Path(tmp)), RTL)
            report.assert_called_once_with(measure.BOARD, b"report")
            for arg in ("ir", "sv", "--sim"):
                def changed(binary, work, mode, args):
                    data, _ = reference(binary, work, mode, args)
                    if arg in args and mode == "board" and "-P" in args:
                        data += b"extra"
                    return data, 0

                with patch.object(measure, "invoke", changed), self.assertRaises(ValueError):
                    measure.preflight(None, Path(tmp))

    @patch.object(measure, "preflight", return_value=RTL)
    def test_order_and_repeat(self, _):
        def timed(binary, work, mode, args):
            self.assertEqual(args, ("--emit", "sv"))
            return (b"" if mode == "conflict" else RTL), 2.1

        with patch.object(measure, "invoke", timed):
            rows = list(measure.measure(None, 10))
        self.assertEqual(len(rows), 10)
        self.assertGreater(len({row["order"] for row in rows}), 1)
        for row in rows:
            self.assertCountEqual(row["order"].split(), ["base", "repeat", "board", "conflict"])
            for mode in measure.MODES:
                self.assertEqual(row[mode + "_ms"], 2.1)
        with patch.object(measure, "invoke", return_value=(b"wrong", 2.1)), self.assertRaises(ValueError):
            list(measure.measure(None, 1))
