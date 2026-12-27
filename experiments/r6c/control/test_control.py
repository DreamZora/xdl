"""Hand-computed checks independent of the queue implementation."""
from itertools import product
import unittest

from ...axi_lite.protocol import check
from . import COMMAND, DST, IDLE, LENGTH, SRC, Control
from .vectors import A, B, aw, suite, w


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.counts = suite()

    def test_split_pairs_and_collision(self):
        post = [None, *(p for _, p, _ in self.rows)]
        self.assertEqual((post[2]["awready"], post[2]["wready"], post[2]["bvalid"]), (0, 1, 0))
        self.assertEqual((post[3]["src"], post[3]["dst"], post[3]["rdata"]), (A, 0, 0))
        self.assertEqual((post[6]["awready"], post[6]["wready"], post[6]["bvalid"]), (1, 0, 0))
        self.assertEqual((post[7]["dst"], post[7]["rdata"]), (B, 0))
        self.assertEqual((post[9]["length"], post[9]["rdata"]), (27, 0))
        for value in post[9:37]:
            self.assertEqual([value[k] for k in ("src", "dst", "length")], [A, B, 27])

    def test_status_and_stalls(self):
        post = [None, *(p for _, p, _ in self.rows)]
        for n in (11, 12, 13, 14):
            self.assertEqual((post[n]["start"], post[n]["bvalid"]), (int(n == 11), 1))
        self.assertEqual([post[n]["rdata"] for n in (11, 12, 14, 15, 16, 20, 21)], [0, 0, 1, 1, 1, 6, 6])
        self.assertEqual([post[n]["bresp"] for n in (16, 18, 25, 27, 29, 35)], [2]*6)
        self.assertEqual((post[20]["ack"], post[21]["ack"], post[23]["start"]), (1, 0, 1))
        self.assertEqual((post[32]["ack"], post[35]["start"]), (1, 0))
        self.assertTrue(all(x > 0 for x in self.counts["stalls"].values()))
        self.assertEqual(self.counts["handshake_order"], dict(aw_first=30, w_first=29, together=123))

    def test_all_masks(self):
        d = Control()
        for (addr, field), mask in product(((SRC, "src"), (DST, "dst"), (LENGTH, "length"),
                                             (COMMAND, "start"), (COMMAND, "ack")), range(16)):
            value = 1 if field == "start" else 2 if field == "ack" else 0x12345678
            d.step(IDLE | dict(rst=1))
            d.step(IDLE | w(value, mask))
            _, post, _ = d.step(IDLE | aw(addr) | dict(wstrb=15-mask))
            self.assertEqual(post["bresp"], 0 if mask == 15 else 2)
            self.assertEqual(post[field], (1 if addr == COMMAND else value) if mask == 15 else 0)

    def test_reset_and_side_effect_counts(self):
        self.assertEqual(self.counts["cancelled"], dict(read=2, write=6))
        self.assertEqual(self.counts["start"], [11, 23, 231, 308, 324, 454])
        self.assertEqual(self.counts["ack"], [20, 32, 37, 274, 326, 358, 390, 422])
        self.assertEqual(sum(before["start"] for pins, _, before in self.rows if not pins["rst"]), 5)
        for pins, post, _ in self.rows:
            if pins["rst"]:
                self.assertEqual(post, Control().outputs())
        self.assertEqual(self.rows[-1][2]["rdata"], A)

    def test_first_error_is_checked(self):
        bad = list(self.rows)
        pins, after, before = bad[4]
        bad[4] = pins | dict(wdata=0), after, before
        with self.assertRaisesRegex(ValueError, "sample 5 wdata: changed"):
            check(bad)
        bad = list(self.rows)
        pins, after, before = bad[15]
        bad[15] = pins, after, before | dict(rdata=2)
        with self.assertRaisesRegex(ValueError, "sample 16 rdata: changed"):
            check(bad)
