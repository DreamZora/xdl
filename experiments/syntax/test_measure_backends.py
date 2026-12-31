"""A missing phase, unsupported target or failed replay is never a fast sample."""

import unittest

from .check import packed
from .ir import width
from .measure_backends import TOPS, bench_ports, durations, snapshot, summarize, vectors
from .project import Project


class MeasurementTests(unittest.TestCase):
    def test_yosys_timing_boundaries(self):
        valid = "[00000.001000] XUMI_READ\n[00000.001257] XUMI_SYNTH\n[00000.100258] XUMI_DONE\n"
        self.assertEqual(durations(valid), (257, 99001))
        for broken in ("", valid + valid, valid.replace("XUMI_DONE", "OTHER"),
                       valid.replace("001257", "000001")):
            with self.subTest(log=broken), self.assertRaises(RuntimeError):
                durations(broken)

    def test_partial_or_inconsistent_runs_are_not_summarized(self):
        good = dict(status="ok", cells=18, dffs=5, size_B=423, rebuilt=1,
                    samples=95, total_ms=100)
        other = good | dict(total_ms=150)
        self.assertEqual(summarize([good, other])["total_ms"], 125)
        for bad in ("failed", "timeout", "unsupported", "mismatch", "tool_failure"):
            with self.subTest(status=bad), self.assertRaises(ValueError):
                summarize([good, other, dict(status=bad)])
        for key in ("dffs", "cells", "samples", "size_B", "rebuilt"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                summarize([good, other | {key: 0}])

    def test_each_edit_is_real_and_has_consistent_ports(self):
        counts = {"Blink": 95, "Adder": 50, "Pair": 530, "Fifo2": 192, "Fifo": 422}
        self.assertCountEqual(counts, TOPS)
        for top, count in counts.items():
            with self.subTest(top=top):
                project = Project()
                files, params = snapshot(top, False)
                first = project.build(files, top, params)
                files, params = snapshot(top, True)
                second = project.build(files, top, params)
                self.assertNotEqual(first.rtl(), second.rtl())
                self.assertEqual(second.rebuilt, (top,))
                self.assertEqual(len(second.reused), 4 if top == "Pair" else 0)
                trace = vectors(top)
                self.assertEqual(len(trace), count)
                ports = bench_ports(second.definitions[top])
                inputs = {k: width(v) for k, v in ports.inputs.items() if v != "clock"}
                outputs = {k: width(v) for k, v in ports.outputs.items()}
                for stimulus, *checks in trace:
                    packed(inputs, stimulus)
                    for expected in checks:
                        packed(outputs, expected)
