"""Independent spot checks for the shared and per-instance edit oracles."""
import unittest

from .edits import EVENTS, offset, stimulus, verify
from .oracle import vectors


class Edits(unittest.TestCase):
    def setUp(self):
        self.rows = list(vectors("PeRow", quick=True))

    def test_right_bias_and_shared_wrap(self):
        right = list(offset(self.rows))
        both = list(offset(self.rows, both=True))
        for case, a, b in ((self.rows, 11, 33), (right, 11, 34), (both, 12, 35)):
            out = case[3]["expect"]
            self.assertEqual((out["psum_out0"], out["psum_out1"]), (a, b))
            self.assertEqual(case[4]["expect"], out)  # falling edge
            for i in (1, 2, 3, 15, 16, 17, 22, 23):
                self.assertFalse(any(case[i-1]["expect"].values()))
        self.assertEqual(right[5]["expect"]["psum_out0"], (1 << 32) - 1)
        self.assertEqual(both[5]["expect"]["psum_out0"], 0)
        self.assertEqual(both[23], both[3])

    def test_shared_definition_must_invalidate_callers_and_reuse_multiplier(self):
        changed = list(offset(self.rows, both=True))
        trace = [dict(event=i, after=row["expect"]) for i, row in enumerate(changed, 1)]
        trace.append(dict(status="ok", engine="interpreter", events=24, checked=24))
        good = dict(ok=True, top="PeRow", trace=trace, plan_reused=False, timing_rebound=True,
                    rebuilt=["Pe", "PeRow"], reused=["Mul8"])
        files = stimulus(changed)
        verify(good, files, EVENTS, {"Pe", "PeRow"})
        for bad in [dict(rebuilt=["Pe"]), dict(reused=[]), dict(plan_reused=True),
                    dict(trace=trace[1:])]:
            with self.assertRaises(ValueError):
                verify(good | bad, files, EVENTS, {"Pe", "PeRow"})

    def test_stale_expected_requires_the_entire_correct_prefix(self):
        files = stimulus(self.rows) | {"PeRow.xdl": "right.psum_out"}
        event = dict(index=4, kind="event", phase="after", signal="psum_out1",
                     expected=33, actual=34, inputs=self.rows[3]["inputs"])
        diagnostic = dict(code="E_MISMATCH", event=event, instance="PeRow",
                          primary=dict(file="PeRow.xdl", line=1, column=7, end_column=15),
                          secondary=dict(file="row.jsonl", line=4))
        prefix = [dict(event=i, after=row["expect"]) for i, row in enumerate(self.rows[:3], 1)]
        good = dict(ok=False, diagnostic=diagnostic, trace=prefix)
        verify(good, files, EVENTS, "E_MISMATCH")
        for response in (good | dict(trace=prefix[1:]),
                         good | dict(diagnostic=diagnostic | dict(event=event | dict(index=5)))):
            with self.assertRaises(ValueError):
                verify(response, files, EVENTS, "E_MISMATCH")
