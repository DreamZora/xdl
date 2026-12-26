"""Coverage of the fixed stimulus, independent of the HDL and bus monitor."""
from collections import Counter
from itertools import product
import unittest

from .bridge import IDLE, INPUTS, OUTPUTS, QUIET, Request, plans, vectors


class BridgeVectors(unittest.TestCase):
    def test_lane_table_and_destructive_reads(self):
        legal = {(0, 0, 1), (1, 0, 2), (2, 0, 4), (3, 0, 8),
                 (0, 1, 3), (2, 1, 12), (0, 2, 15)}
        requests = [p.req for p in plans() if p.req.addr in range(0x1000, 0x1008)]
        observed = {(r.addr, r.size_code, r.strb, r.write_en) for r in requests}
        self.assertEqual(observed, set(product(range(0x1000, 0x1008), range(4),
                                               range(16), (0, 1))))
        for req in requests:
            reject_narrow = not req.write_en and req.addr >= 0x1004 and req.size_code != 2
            legal_lane = (req.addr & 3, req.size_code, req.strb) in legal
            self.assertEqual(req.legal(), legal_lane and not reject_narrow, req)
        self.assertTrue(Request(0xFFFFFFFC, fetch=1).legal())
        self.assertFalse(Request(0, 1, fetch=1).legal())
        self.assertFalse(Request(0, size_code=0, strb=1, fetch=1).legal())

    def test_cycle_contract(self):
        rows = list(vectors())
        self.assertEqual(len(rows), 2260)
        self.assertEqual(rows[0], (dict(dict.fromkeys(INPUTS, 0), rst=1), IDLE, QUIET))
        self.assertEqual(rows[-1], (dict.fromkeys(INPUTS, 0), IDLE, IDLE))
        # The first write is split. Its response is held behind a pending
        # byte read. Only after B is taken can that read reach AR.
        pins, after, before = rows[2]
        self.assertEqual((pins["awready"], pins["wready"]), (1, 0))
        self.assertEqual(before, dict(QUIET, awvalid=1, awaddr=0x1000,
                                     wvalid=1, wstrb=15, wdata=0xA1B2C3D4))
        self.assertEqual(after, dict(QUIET, wvalid=1, wstrb=15, wdata=0xA1B2C3D4))
        self.assertEqual(rows[9][1], dict(QUIET, bready=1))
        self.assertEqual(rows[12][1], dict(QUIET, rsp_valid=1))
        self.assertEqual(rows[21][1], IDLE)
        self.assertEqual(rows[22][1], dict(QUIET, arvalid=1, araddr=0x1000))
        # A byte load still returns the full memory word, including low lanes.
        self.assertEqual(rows[31][2], dict(QUIET, rsp_valid=1, rsp_data=0x89AACCEE))
        self.assertEqual(rows[46][2], dict(QUIET, bready=1, rsp_valid=1, rsp_error=1))
        self.assertEqual(rows[47][1], dict(QUIET, arvalid=1, araddr=0x80000000, arprot=4))
        self.assertEqual(rows[49][2], dict(QUIET, rready=1, rsp_valid=1, rsp_error=1))
        # Legal subordinate that waits until *after* both VALIDs before READY.
        self.assertEqual(tuple(rows[51][0][k] for k in ("awready", "wready")), (0, 0))
        self.assertEqual(tuple(rows[51][2][k] for k in ("awvalid", "wvalid")), (1, 1))
        self.assertEqual(tuple(rows[52][0][k] for k in ("awready", "wready")), (1, 1))

    def test_transfer_and_stall_coverage(self):
        rows = list(vectors())
        transfers, maxima, waits, orders = Counter(), Counter(), Counter(), Counter()
        cancelled = []
        issued = {}
        for n, (inputs, after, before) in enumerate(rows):
            for pins, schema in ((inputs, INPUTS), (before, OUTPUTS), (after, OUTPUTS)):
                self.assertEqual(pins.keys(), schema.keys())
                for key, value in pins.items():
                    self.assertIs(type(value), int)
                    self.assertTrue(0 <= value < (1 << schema[key]))
            if inputs["rst"]:
                self.assertEqual(after, IDLE)
                if n:
                    cancelled.append(n+1)
                waits.clear()
                continue
            old = inputs | before
            if old["req_valid"] and old["req_ready"]:
                issued.clear()
                transfers["reject"] += after["rsp_error"]
                self.assertEqual(after["awvalid"], after["wvalid"])
                self.assertEqual(after["arvalid"] + after["awvalid"] + after["rsp_error"], 1)
            if old["req_valid"] and not old["req_ready"]:
                for name in ("req_valid", "addr", "req_data", "write_en", "fetch", "strb", "size_code"):
                    self.assertEqual(inputs[name], rows[n+1][0][name])
            for ch in ("aw", "w", "b", "ar", "r", "req_", "rsp_"):
                valid, ready = old[ch + "valid"], old[ch + "ready"]
                waits[ch] = waits[ch]+1 if valid and not ready else 0
                maxima[ch] = max(maxima[ch], waits[ch])
                if valid and ready:
                    issued[ch] = n
                    transfers[ch] += 1
                    if ch == "b":
                        aw, w = issued["aw"], issued["w"]
                        orders["together" if aw == w else "aw" if aw < w else "w"] += 1
        self.assertEqual(cancelled, [146, 151, 158, 162, 169, 174, 178, 184, 189])
        self.assertEqual(transfers, dict(aw=22, w=22, b=19, ar=16, r=14,
                                         req_=1047, rsp_=1038, reject=1006))
        self.assertEqual(maxima, dict(aw=17, w=7, b=13, ar=17, r=11, req_=32, rsp_=13))
        self.assertEqual(orders, dict(together=16, w=2, aw=1))

    def test_exokay_is_separate_and_fails_closed(self):
        for reserved in (False, True):
            codes = {"r": set(), "b": set()}
            for pins, _, before in vectors(include_reserved=reserved):
                for ch in codes:
                    if not pins["rst"] and pins[ch+"valid"]:
                        code = pins[ch+"resp"]
                        codes[ch].add(code)
                        if code:
                            self.assertEqual((before["rsp_valid"], before["rsp_error"],
                                              before["rsp_data"]), (1, 1, 0))
            for seen in codes.values():
                self.assertEqual(seen, {0, 1, 2, 3} if reserved else {0, 2, 3})
