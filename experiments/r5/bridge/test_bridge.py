"""Offline checks of the independent request schedule and bus responses."""
from collections import Counter
import unittest

from . import IDLE, coverage, plans, suite


class Bridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = suite()

    def test_local_matrix(self):
        # Each ordinary memory word admits 4 byte, 2 half, 1 word and
        # 1 fetch read. The two side-effect words permit word reads only.
        matrix = list(plans())[20:]
        self.assertEqual(len(matrix), 3 * 4 * 4 * 16 * 2 * 2)
        valid = Counter((p.req.addr & ~3, p.req.write_en) for p in matrix if p.req.legal())
        self.assertEqual(valid, {(base, wr): (7 if wr else reads)
                                 for base, reads in ((0x80000400, 8), (0x1004, 2), (0x1078, 2))
                                 for wr in (0, 1)})
        totals = coverage(self.rows)
        self.assertEqual((len(self.rows), totals["accepted"], totals["delivered"]), (6305, 3092, 3084))
        self.assertEqual((totals["address"], totals["completed"], totals["errors"]), (48, 44, 4))
        self.assertEqual((totals["size_0"], totals["size_1"], totals["size_2"]), (22, 13, 13))

    def test_write_phases(self):
        for pins, _, pre in self.rows[2:5]:
            self.assertEqual((pre["htrans"], pre["haddr"], pre["hwdata"]), (2, 0x80000403, 0))
            self.assertEqual(pins["addr"], 0x80000004)
        for pins, _, pre in self.rows[5:8]:
            self.assertEqual((pre["htrans"], pre["hwdata"], pre["rsp_valid"]),
                             (0, 0x44000000, pins["hready"]))
        self.assertEqual(self.rows[8][2]["hwdata"], 0)
        self.assertEqual(self.rows[8][2]["rsp_valid"], 1)

    def test_frozen_reply_and_reset(self):
        pins = [i["hrdata"] for i, _, _ in self.rows[14:18]]
        self.assertEqual(len(set(pins)), 4)
        self.assertEqual({pre["rsp_data"] for _, _, pre in self.rows[14:18]}, {pins[0]})
        cancelled = [post for i, post, _ in self.rows[1:] if i["rst"]]
        self.assertEqual(cancelled, [IDLE] * 8)

    def test_errors(self):
        for sample in (22, 28):
            self.assertEqual([(i["hready"], i["hresp"], p["rsp_valid"], p["rsp_error"], p["rsp_data"])
                              for i, _, p in self.rows[sample-1:sample+1]],
                             [(0, 1, 0, 0, 0), (1, 1, 1, 1, 0)])
        for n, field, value in ((21, "hresp", 0), (22, "hready", 0), (22, "hresp", 0)):
            corrupt = list(self.rows)
            pins, post, pre = corrupt[n]
            corrupt[n] = pins | {field: value}, post, pre
            with self.assertRaisesRegex(ValueError, "sample 23:"):
                coverage(corrupt)
