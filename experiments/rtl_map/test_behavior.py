"""Freeze the observation boundary and reject unrelated simulator failures."""
from subprocess import CompletedProcess
import unittest

from .behavior import FIRST, ToolFailure, _require_fault, vectors


class TraceBehavior(unittest.TestCase):
    def test_pre_and_post_edge_reset_and_rollover(self):
        rows = list(vectors(2))
        self.assertEqual(len(rows), 260)
        self.assertEqual(rows[1], (
            dict(rst=0, data_a=255, data_b=37),
            dict(a=0, b=39, copy_a=0, copy_b=39),
            dict(a=255, b=37, copy_a=255, copy_b=37)))
        inputs, after, before = rows[128]
        self.assertEqual(before["b"], inputs["data_b"] - 2)
        self.assertEqual(after["b"], inputs["data_b"])
        _, after, before = rows[256]
        self.assertEqual((before["a"], after["a"]), (241, 242))
        inputs, after, before = rows[258]
        self.assertEqual(inputs["rst"], 1)
        self.assertEqual((before["a"], before["b"]), (13, 76))
        self.assertEqual((after["a"], after["b"]), (12, 74))
        self.assertEqual(rows[259][1], dict(a=26, b=113, copy_a=26, copy_b=113))

    def test_only_primary_ports_swapped(self):
        for step in (1, 2):
            good, bad = list(vectors(step)), list(vectors(step, True))
            self.assertEqual(good[0], bad[0])
            self.assertEqual(FIRST, dict(sample=2, phase="before", signal="a",
                                         expected=good[1][2]["a"], actual=bad[1][2]["a"]))
            for (inputs, *phases), (actual, *changed) in zip(good, bad, strict=True):
                self.assertEqual(inputs, actual)
                for normal, altered in zip(phases, changed, strict=True):
                    self.assertEqual(altered, dict(normal, a=normal["b"], b=normal["a"]))

    def test_tool_failure_is_not_a_swap(self):
        with self.assertRaisesRegex(ValueError, "undetected"):
            _require_fault(lambda: None, "vvp", "sample 2")
        for tool, code, text in [("iverilog", 1, "sample 2"), ("vvp", 2, "sample 2"),
                                 ("vvp", 1, "sample 3")]:
            def fail():
                raise ToolFailure(CompletedProcess([tool], code, text))

            with self.assertRaises(ToolFailure):
                _require_fault(fail, "vvp", "sample 2")
