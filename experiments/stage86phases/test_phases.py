"""Check the sample order, cross-process clock boundaries and failed requests."""
from itertools import permutations
import unittest

from ..stage86edits import STEPS, schedule
from . import GROUPS, LABELS, PHASES, ordered
from .report import phases, summarize


def example(step="leaf", mode="fresh"):
    counts = [1, 2, 1, 1, 1, 1, 1, 1, 1, 1, 2, 7, 6, 6, 1, 6, 2]
    if step == "error":
        counts = [1, 2, 1, 1, 1, 1] + [0] * 10 + [1]
    ns = [10*n for n in counts]
    end = 200 + sum(ns)
    ready = 160 if mode == "fresh" else 5
    return dict(mode=mode, step=step, start_ns=100, save_ns=20,
                spawn_ns=30 if mode == "fresh" else 0, response_ns=end-100,
                trace_received_ns=end+5, trace=[ready, 200, end, ns, counts])


class Boundaries(unittest.TestCase):
    def test_orders(self):
        series = list(ordered(6))
        self.assertEqual([row[:3] for row in series], list(schedule(6)))
        for step in STEPS:
            for mode in ("fresh", "hot"):
                orders = {row[3] for row in series if row[1:3] == (step, mode)}
                self.assertEqual(orders, set(permutations(LABELS)))

    def test_parent_and_child_clocks(self):
        row = example()
        row["response_ns"] -= 2
        p = phases(row)
        self.assertEqual((p["startup"], p["receive"], p["after_read"], p["after_flush"]),
                         (40, 40, 2, 0))
        self.assertEqual(sum(p[k] for k in GROUPS), p["service"])
        hot = phases(example(mode="hot"))
        self.assertEqual((hot["startup"], hot["receive"]), (0, 80))

    def test_lost_sample_and_phantom_execution(self):
        for step, count in (("leaf", 5), ("error", 1)):
            row = example(step)
            row["trace"][4][PHASES.index("step")] = count
            with self.assertRaisesRegex(ValueError, "coverage"):
                phases(row)

    def test_compilation_failure(self):
        p = phases(example(step="error"))
        self.assertEqual((p["build"], p["walk"], p["output"]), (10, 10, 10))
        self.assertEqual((p["model"], p["execute"], p["vectors"]), (0, 0, 0))

    def test_lost_time_and_wrong_process(self):
        for index, value in ((0, 99), (1, 149), (2, 290)):
            row = example()
            row["trace"][index] = value
            with self.assertRaisesRegex(ValueError, "interval"):
                phases(row)
        row = example()
        row["trace"][3][0] += 1
        with self.assertRaisesRegex(ValueError, "interval"):
            phases(row)

    def test_build(self):
        with self.assertRaisesRegex(ValueError, "wrong program"):
            summarize(dict(probe={}))
