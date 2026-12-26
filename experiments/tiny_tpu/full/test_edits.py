"""Check the independent bias calculation, invalidation and failure criteria."""
from itertools import islice
import unittest

from ..oracle import unpack
from .edits import ARRAY, EVENTS, PE, TOP, add_lanes, offset, stimulus, verify
from .oracle import vectors


class Edits(unittest.TestCase):
    def setUp(self):
        self.rows = list(islice(vectors(), 34))

    def test_bias_reaches_each_registered_neighbour_one_edge_later(self):
        local = list(offset(self.rows))
        self.assertEqual(local[:3], self.rows[:3])
        self.assertEqual(local[3]["expect"]["dbg_psum"], 1 << 192)
        self.assertEqual(local[3]["expect"], local[4]["expect"])
        self.assertEqual(local[5]["expect"]["dbg_psum"], (1 << 192) + (1 << 320))
        self.assertEqual(local[6]["expect"]["dbg_south"], 0)
        self.assertEqual(local[7]["expect"]["dbg_south"], 1 << 64)
        # C[0][2] is written at t=11, two edges later than C[0][0].
        self.assertEqual(local[24]["expect"]["c_buf"], self.rows[24]["expect"]["c_buf"])
        self.assertEqual(unpack(local[25]["expect"]["c_buf"], 32)[:4], (-1, -2, -2, 0))

    def test_shared_update_adds_four_per_output_with_lane_local_wrap(self):
        self.assertEqual(add_lanes(0xffffffff, [1, 0]), 0)
        both = list(offset(self.rows, shared=True))
        self.assertEqual(unpack(both[3]["expect"]["dbg_psum"], 32),
                         (1,) * 6 + (2,) + (1,) * 9)
        self.assertEqual(unpack(both[9]["expect"]["dbg_psum"], 32),
                         (1, 1, 1, 1, 2, 2, 3, 2, 3, 3, 4, 3, 4, 4, 5, 4))
        self.assertEqual(unpack(both[31]["expect"]["c_buf"], 32)[-1], 0)
        self.assertEqual(unpack(both[33]["expect"]["c_buf"], 32),
                         (3, 2, 2, 0, -1, -2, -2, -4, -5, -6, -6, -8, -9, -10, -10, -12))

    def test_local_change_must_invalidate_the_top_but_reuse_both_leaf_definitions(self):
        rows = list(offset(self.rows))
        trace = [dict(event=i, after=row["expect"]) for i, row in enumerate(rows, 1)]
        trace.append(dict(engine="interpreter", status="ok", events=34, checked=34))
        files = stimulus(rows)
        changed = {"Array4", "TinyTpu"}
        good = dict(ok=True, top="TinyTpu", rebuilt=sorted(changed),
                    reused=["Input4", "Controller4", "Result4", "Pe", "Mul8"],
                    timing_rebound=True, plan_reused=False, trace=trace)
        verify(good, files, EVENTS, changed)
        for bad in [dict(rebuilt=["Array4"]), dict(reused=good["reused"][:-1]),
                    dict(plan_reused=True), dict(trace=trace[1:])]:
            with self.assertRaises(ValueError):
                verify(good | bad, files, EVENTS, changed)

    def test_stale_expectation_requires_the_correct_lane_and_full_prefix(self):
        files = stimulus(self.rows) | {TOP: "        drive dbg_psum = array4.dbg_psum"}
        event = dict(index=4, kind="event", phase="after", signal="dbg_psum",
                     expected=0, actual=1 << 192, inputs=self.rows[3]["inputs"])
        d = dict(code="E_MISMATCH", event=event, instance="TinyTpu",
                 primary=dict(file=TOP, line=1, column=33, end_column=41),
                 secondary=dict(file=EVENTS["events"], line=4))
        prefix = [dict(event=i, after=row["expect"]) for i, row in enumerate(self.rows[:3], 1)]
        good = dict(ok=False, diagnostic=d, trace=prefix)
        verify(good, files, EVENTS, "E_MISMATCH")
        for bad in [dict(trace=prefix[:-1]), dict(diagnostic=d | dict(event=event | dict(actual=1 << 160))),
                    dict(diagnostic=d | dict(secondary=d["secondary"] | dict(line=5)))]:
            with self.assertRaises(ValueError):
                verify(good | bad, files, EVENTS, "E_MISMATCH")

    def test_width_error_must_identify_the_call_and_the_right_reference(self):
        files = stimulus(self.rows) | {
            ARRAY: "                       weight_in = row_weight1, act_in = pe11.act_out, psum_in = pe02.act_out)",
            PE: "    in act_in: uint[8] @core, in psum_in: uint[32] @core,",
        }
        d = dict(code="E_TYPE", message="expected Uint(32), got Uint(8) for pe12.psum_in",
                 instance="TinyTpu.array4.pe12",
                 primary=dict(file=ARRAY, line=1, column=87, end_column=94),
                 secondary=dict(file=PE, line=1, column=34, end_column=41))
        good = dict(ok=False, diagnostic=d)
        verify(good, files, EVENTS, "E_TYPE")
        # The other reference on that same line also ends in act_out.
        wrong = d["primary"] | dict(column=63, end_column=70)
        for bad in [dict(instance="TinyTpu.array4.pe11"), dict(primary=wrong),
                    dict(secondary=d["secondary"] | dict(column=8, end_column=14))]:
            with self.assertRaisesRegex(ValueError, "wrong binding"):
                verify(good | dict(diagnostic=d | bad), files, EVENTS, "E_TYPE")
