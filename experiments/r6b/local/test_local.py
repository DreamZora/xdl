"""Offline cross-checks. Inject mistakes independently of the execution model."""
import unittest

from .. import baseline
from . import BASE, PROGRAM, RX, TX, suite
from .check import compare, inspect, prepare


class ShortPrograms(unittest.TestCase):
    def test_hand_schedule_matches_instruction_model(self):
        rows, reports = prepare()
        self.assertEqual(len(rows), 321)
        self.assertEqual(sum(v["retired"] for v in reports.values()), 62)
        self.assertEqual(sum(len(v["overlap"]) for v in reports.values()), 32)
        self.assertEqual(sum(len(v["dropped"]) for v in reports.values()), 13)
        self.assertEqual(sum(d[2] for v in reports.values() for d in v["dropped"]), 3)

    def test_pair_retirements_and_effects(self):
        self.assertEqual(PROGRAM, baseline.PROGRAM)
        old = baseline.audit(baseline.old_rows())
        cases = suite()
        for name in ("paired", "fast", "stalled", "error"):
            new = baseline.audit(cases[name], overlap=True)
            for key in ("effects", "commits"):
                self.assertEqual([x[1:] for x in new[key]], [x[1:] for x in old[key]])
            self.assertEqual([r[1] for r in new["discarded"]], [BASE+16, BASE+24])
            self.assertEqual([r[2] for r in new["discarded"]], [int(name == "error")]*2)
        before = inspect(baseline.old_rows())
        after = inspect(cases["paired"])
        self.assertEqual((before["samples"], after["samples"]), (53, 35))
        self.assertEqual(before["overlap"], [])
        self.assertEqual(after["overlap"], [4, 6, 8, 10, 14, 27])
        self.assertEqual(before["request_stalls"], after["request_stalls"])
        self.assertEqual(before["response_stalls"], after["response_stalls"])
        self.assertEqual(after["data"], [[20, "R", RX, 15, 0], [31, "W", TX, 15, 100]])

    def test_alu_load_store_and_jalr(self):
        for name in ("indirect", "indirect_error"):
            rows = suite()[name]
            report = inspect(rows)
            self.assertEqual(report["dropped"], [[15, 12, int(name == "indirect_error")], [58, 44, 0]])
            self.assertEqual(report["scratch_writes"], [[27, 0xF8C0FFEE], [41, 0xFFF8FFEE]])
            wb = {out["rd"]: out["rd_data"] for _, _, out in rows if out["rd_we"]}
            self.assertEqual((wb[5], wb[7]), (BASE+4, BASE+12))
            self.assertEqual([wb[i] for i in (8, 9, 11)], [0xFFFFFFF8]*3)

    def test_boundary_and_same_target(self):
        rows = suite()["boundaries"]
        overlap = {pre["pc"]-BASE: pre["req_valid"] for _, _, pre in rows if pre["retire"]}
        self.assertEqual(overlap, {0: 1, 1016: 1, 1020: 0, 1024: 0, -4: 0, 12: 1, 16: 1, 20: 0})
        addr = [pre["addr"]-BASE for i, _, pre in rows if i["req_ready"] and pre["fetch"]]
        self.assertEqual(addr, [0, 4, 1016, 1020, 1024, -4, 12, 16, 20])

    def test_negative_controls(self):
        def corrupt(name, n, side, **values):
            rows = suite()[name]
            row = list(rows[n-1])
            row[side] = row[side] | values
            rows[n-1] = tuple(row)
            return rows

        with self.assertRaisesRegex(ValueError, "sample 9: changed request"):
            inspect(corrupt("indirect", 9, 2, addr=BASE+16))
        with self.assertRaisesRegex(ValueError, "sample 9: withdrawn request"):
            inspect(corrupt("indirect", 9, 2, req_valid=0))
        with self.assertRaisesRegex(ValueError, "sample 9: duplicate"):
            inspect(corrupt("indirect", 9, 2, retire=1))
        with self.assertRaisesRegex(ValueError, "sample 10: illegal overlap"):
            inspect(corrupt("boundaries", 10, 2, req_valid=1, fetch=1, addr=BASE+1024))
        with self.assertRaisesRegex(ValueError, "sample 37: stale scratch word"):
            inspect(corrupt("indirect", 37, 0, rdata=0x11C0FFEE))
        with self.assertRaisesRegex(ValueError, "sample 11 after fetch"):
            compare(corrupt("fast", 11, 1, fetch=0))
