"""Synthetic traffic for independent channel checks. No DMA, CPU or memory model."""
from itertools import combinations, product
import unittest

from .. import INPUTS, OUTPUTS
from . import check

AW = dict(awvalid=1, awready=1, awsize=2, awburst=1, awaddr=0xFFC)
AR = dict(arvalid=1, arready=1, arsize=2, arburst=1, araddr=0x1000)
W = dict(wvalid=1, wready=1, wstrb=15, wlast=1, wdata=0x11223344)
R = dict(rvalid=1, rready=1, rlast=1, rdata=0x99887766)
B = dict(bvalid=1, bready=1)
RESET = dict(rst=1)


def rows(*beats):
    result = []
    for n, beat in enumerate((RESET, *beats)):
        pins = {k: beat.get(k, 0) for k in INPUTS}
        pre = {k: beat.get(k, 0) for k in OUTPUTS}
        result.append((pins, dict.fromkeys(OUTPUTS, 0), pre if n else None))
    return result


class Channels(unittest.TestCase):
    def reject(self, n, pin, *beats, **config):
        with self.assertRaisesRegex(ValueError, f"^sample {n}.*{pin}"):
            check(rows(*beats), **config)

    def test_independent_stalls_and_old_response_replacement(self):
        # Address and data can arrive in either order. Keep each stalled
        # payload steady while entirely unrelated channels make progress.
        aw = dict(AW, awaddr=0xFF0, awlen=3)
        ar = dict(AR, arlen=3)
        w = dict(W, wlast=0)
        r = dict(R, rlast=0)
        trace = rows(
            dict(aw, awready=0) | dict(ar, arready=0) | w,
            dict(aw, awready=0) | ar | dict(w, wready=0),
            aw | w | dict(r, rresp=2, rready=0),
            w | dict(r, rresp=2),
            dict(W, wstrb=7) | r,
            dict(B, bresp=3, bready=0) | r,
            dict(B, bresp=3) | dict(R, rready=0),
            R | AR | AW | dict(W, wstrb=1),
            R | B | dict(AR, araddr=0xFFFFFFFC) | AW,
            R | dict(W, wstrb=3),
            B,
        )
        stats = check(trace)
        self.assertEqual(stats["handshakes"], dict(aw=3, w=6, b=3, ar=3, r=6))
        self.assertEqual(stats["handshake_order"], dict(aw_first=1, w_first=1, together=1))
        self.assertEqual(stats["stalls"], dict(aw=2, w=1, b=1, ar=1, r=2))
        self.assertEqual(stats["longest_stall"]["r"], 1)
        self.assertEqual(stats["responses"]["r"]["10"], 1)
        self.assertEqual(stats["responses"]["b"]["11"], 1)
        self.assertEqual(stats["peak"], dict(read=1, write=1))

    def test_interleaved_reads_reordered_b_and_w_ahead_by_two(self):
        trace = rows(
            dict(AR, arlen=2) | dict(W, wlast=0),
            dict(AR, arid=1, arlen=1) | W,
            W | dict(R, rid=1, rlast=0),
            dict(AW, awaddr=0xFF8, awlen=1) | dict(R, rlast=0),
            dict(AW, awid=1) | dict(R, rid=1),
            dict(B, bid=1) | dict(R, rlast=0),
            B | R,
        )
        stats = check(trace, depth=2, ids=2)
        self.assertEqual(stats["peak"], dict(read=2, write=2))
        self.assertEqual(stats["bypass_beats"], dict(r=2, b=1))
        self.assertEqual(stats["handshake_order"]["w_first"], 2)

    def test_all_separate_two_address_positions(self):
        # Insert two AW handshakes among two ordered bursts of data. Neither
        # address carries an ID distinct from its neighbour.
        for first, second in product(range(1, 5), repeat=2):
            length = first + second + 2
            for positions in combinations(range(length), 2):
                addresses = iter(dict(AW, awaddr=addr, awlen=count-1)
                                 for addr, count in ((0, first), (16, second)))
                data = iter(dict(W, wlast=int(i == count-1))
                            for count in (first, second) for i in range(count))
                beats = [next(addresses if i in positions else data) for i in range(length)]
                stats = check(rows(*beats, B, B), depth=2)
                self.assertEqual(stats["handshakes"]["b"], 2)

    def test_reset_cancels_beats_and_held_offers(self):
        pending = AR | AW | W
        stall = dict(B, bready=0) | dict(R, rready=0)
        stats = check(rows(pending, stall, RESET | R | B, pending, B | R))
        self.assertEqual(stats["cancelled"], dict(read=1, write=1))
        self.assertEqual(stats["handshakes"]["b"], 1)
        self.reject(4, "rid", pending, RESET, R)
        self.reject(4, "bid", pending, RESET, B)
        self.reject(4, "wlast", W, RESET, dict(W, wlast=0) | AW)
        first = rows()
        first[0][1]["awvalid"] = 1
        with self.assertRaisesRegex(ValueError, "sample 1 awvalid"):
            check(first)

    def test_stalls_hold_every_channel(self):
        for ch, start, beat, field in (
            ("aw", {}, AW, "awaddr"), ("ar", {}, AR, "arid"), ("w", {}, W, "wdata"),
            ("b", AW | W, B, "bresp"), ("r", AR, R, "rlast"),
        ):
            with self.subTest(channel=ch):
                hold = beat | {ch+"ready": 0}
                self.reject(4, ch+"valid", start, hold, {})
                self.reject(4, field, start, hold, beat | {field: beat.get(field, 0)^1})
                self.reject(3, "unfinished", start, hold)
        held = dict(W, wready=0)
        stats = check(rows(*([held]*513), W, AW, B))
        self.assertEqual(stats["longest_stall"]["w"], 513)

    def test_last_and_response_ancestry(self):
        self.reject(2, "rid", AR | dict(R, rready=0))
        self.reject(2, "bid", AW | W | dict(B, bready=0))
        self.reject(3, "bvalid", AW, W | B)
        self.reject(3, "bid", W, AW | B)
        self.reject(3, "bid", AW | W, dict(B, bid=1), ids=2)
        self.reject(3, "rid", AR, dict(R, rid=1), ids=2)
        self.reject(4, "rid", AR, R, R)
        self.reject(4, "bid", AW | W, B, B)
        self.reject(3, "rlast", AR, dict(R, rlast=0))
        self.reject(4, "rlast", dict(AR, arlen=1), AR, R, depth=2)
        self.reject(3, "wlast", W, dict(AW, awaddr=0, awlen=1))
        self.reject(3, "wlast", AW, dict(W, wlast=0))
        self.reject(5, "wlast", *([dict(W, wlast=0)]*4))
        self.reject(3, "unfinished", dict(AR, arlen=1), dict(R, rlast=0, rresp=2))
        self.reject(3, "unfinished", dict(AW, awaddr=0, awlen=1), dict(W, wlast=0))

    def test_address_masks_response_codes_and_depth(self):
        for ch, req in (("ar", AR), ("aw", AW)):
            self.reject(2, "4 KiB", req | {ch+"addr": 0xFFC, ch+"len": 1, ch+"ready": 0})
            for field, value in (("id", 1), ("size", 1), ("addr", 3), ("burst", 2), ("len", 4)):
                self.reject(2, ch+field, req | {ch+field: value})
        self.reject(2, "wdata", dict(W, wdata=1<<32))
        for mask in set(range(16)) - {1, 3, 7, 15}:
            self.reject(2, "wstrb", dict(W, wstrb=mask))
        self.reject(2, "wstrb", dict(W, wstrb=7, wlast=0))
        self.reject(3, "rresp", AR, dict(R, rresp=1))
        self.reject(3, "bresp", AW | W, dict(B, bresp=1))
        self.reject(3, "depth", AR, AR)
        self.reject(3, "depth", W, W)
        self.reject(4, "depth", AW, AW, AW, depth=2)
        self.reject(4, "depth", AR, AR, AR, depth=2)
        for config in (dict(ids=0), dict(depth=3), dict(depth=True)):
            self.reject(1, "depth", **config)
