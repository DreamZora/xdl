"""Ordering and reconstruction rules independent of the local binary."""
import unittest

from . import FORMAL, STEPS, VERSIONS, fixture, schedule
from .report import distribution


class WorkloadTests(unittest.TestCase):
    def test_continuous_and_counterbalanced(self):
        order = list(schedule(FORMAL))
        self.assertEqual(len(order), 4244)
        for version in VERSIONS:
            hot = [s for _, s, v, m in order if v == version and m == "hot"]
            self.assertEqual(hot, ["initial", *(STEPS*FORMAL)])
        for step in STEPS:
            first = {}
            for i, s, v, m in order:
                if s == step:
                    first.setdefault(i, (v, m))
            self.assertEqual(set(first.values()), {(v, m) for v in VERSIONS for m in ("fresh", "hot")})
            for choice in set(first.values()):
                self.assertIn(list(first.values()).count(choice), (25, 26))

    def test_each_edit_goes_back_to_same_request_and_files(self):
        files, edits, requests = fixture()
        state = files.copy()
        for i, step in enumerate(STEPS):
            if step in edits:
                path, content = edits[step]
                self.assertNotEqual(state[path], content)
                state[path] = content
            same = state == files and requests[step] == requests["first"]
            self.assertEqual(same, i % 2 == 1, step)

    def test_nearest_rank(self):
        self.assertEqual(distribution(range(1, 102)), dict(p50=51, p95=96, mad=25))
        self.assertEqual(distribution(range(1, 11)), dict(p50=5.5, p95=10, mad=2.5))
