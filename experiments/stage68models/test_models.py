"""Offline source identity, physical arithmetic and unsafe substitutions."""
from decimal import Decimal
from unittest import TestCase

from xumi_tools.coverage import decode
from . import ARCHIVE, GAPS, HERE, margins
from .sources import sources, SPEC
from .switches import chain


class ModelChecks(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = decode(ARCHIVE.read_bytes())
        cls.cases = cls.record["cases"]
        cls.ref = decode((HERE.parent/"stage66route/results.json").read_bytes())

    def test_sources(self):
        self.assertEqual(self.record["sources"], sources())
        self.assertEqual(self.record["spec"], SPEC)
        self.assertEqual(self.record["tools"], self.ref["tools"])
        self.assertEqual(self.record["rejected_models"], ["missing HX1K library", "wrong HX1K library"])
        self.assertEqual((SPEC["max_mhz"], SPEC["min_pulse_ps"], SPEC["max_skew_ps"]), (275, 880, 727))
        self.assertEqual(SPEC["part"], "iCE40HX1K")

    def test_unverified_quantities(self):
        self.assertEqual(set(self.cases), {"seed41", "seed42", "seed43", "violated"})
        for case in self.cases.values():
            self.assertEqual(case["gaps"], GAPS)
            self.assertIsNone(case["hold_slack_ps"])
            self.assertIsNone(case["io_slack_ps"])
            self.assertIs(case["writes"]["signed_off"], False)
            self.assertEqual(len(case["rejected"]), 8)
            self.assertEqual(case["pins"]["independent_wire_minima"], 0)

    def test_sensitivity(self):
        for name, case in self.cases.items():
            bad = name == "violated"
            if bad:
                paths = self.ref["controls"]["violated"]
            else:
                paths = self.ref["seeds"][name]["paths"]
                self.assertEqual(case["sdf"], self.ref["seeds"][name]["files"]["design.sdf"])
            self.assertEqual(case["status"], "violated" if bad else "incomplete")
            for clock in ("tx_clk", "rx_clk"):
                row = case["clocks"][clock]
                passes = not (bad and clock == "tx_clk")
                self.assertEqual(row["negative"], 0 if passes else 33)
                self.assertEqual(row["frequency_in_range"], passes)
                self.assertEqual(row["nominal_pulse_in_range"], passes)
                self.assertEqual(int(row["with_skew_ps"]), paths[clock]["slack_ps"] - 727)

    def test_hold_thresholds(self):
        db = self.record["library"]["mux_ps"]
        for case in self.cases.values():
            self.assertEqual(case["conditional_write_min_ps"], {"328.0003": 24, "320.2855": 1})
            groups = case["writes"]["groups"]
            self.assertEqual({k: v["count"] for k, v in groups.items()}, dict(WDATA=16, WADDR=8, WCLKE=1))
            for name, row in groups.items():
                table = [db[k] for k in row["switches"]]
                self.assertEqual(sum(int(max(Decimal(v[2]) for v in pair)) for pair in table), row["sdf_ps"])
                floor = sum(min(Decimal(v[0]) for v in pair) for pair in table)
                self.assertEqual(floor, Decimal(row["min_sum_ps"]))
                hold = Decimal("27.3525" if name == "WCLKE" else "35.0673")
                required = Decimal(727) + hold - Decimal("434.067")
                self.assertEqual(required, Decimal(row["required_ps"]))
                self.assertEqual(floor - required, Decimal(row["delta_ps"]))
            self.assertEqual(groups["WDATA"]["delta_ps"], "94.7927")
        self.assertEqual(self.cases["seed42"]["writes"]["switches"]["permutation"], 3)

    def test_keep_zero_negative_and_parallel_values(self):
        db = self.record["library"]
        self.assertEqual(db["control_ps"]["SR"]["posedge"]["HOLD"], ["-143.975", "-159.207", "-179.124"])
        self.assertEqual(db["control_ps"]["CEN"]["negedge"]["SETUP"], ["0"]*3)
        self.assertEqual(len(db["io_ps"]["enable"]), 3)
        self.assertEqual(db["io_ps"]["in_pad"], [["590"]*3, ["540"]*3])

    def test_trace_branch_and_broken_links(self):
        valid = ("X4/Y4/lutff_3:out;;1;X3/Y5/local_g0_3;X3/Y5/4.4.lutff_3:out.->.3.5.local_g0_3;1;"
                 "X3/Y5/ram:WDATA_0;X3/Y5/3.5.local_g0_3.->.3.5.ram:WDATA_0;1")
        self.assertEqual(len(chain(valid, "X4/Y4/lc3", "WDATA_0")), 3)
        with self.assertRaisesRegex(ValueError, "wrong launch"):
            chain(valid, "X4/Y4/lc1", "WDATA_0")
        with self.assertRaisesRegex(ValueError, "broken route"):
            chain(valid.replace("4.4.lutff_3", "4.3.lutff_3"), "X4/Y4/lc3", "WDATA_0")
        with self.assertRaisesRegex(ValueError, "wrong switch"):
            chain(valid.replace("3.5.ram:", "3.4.ram:"), "X4/Y4/lc3", "WDATA_0")

    def test_skew_used_once_and_only_within_domain(self):
        row = dict(kind="internal", launch="a", capture="a", model_ps="4273", end="ff/CEN", slack_ps="727")
        self.assertEqual(margins("a", 5000, [row], 727)["negative"], 0)
        self.assertEqual(margins("a", 5000, [row], 728)["negative"], 1)
        with self.assertRaisesRegex(ValueError, "same-clock"):
            margins("a", 5000, [dict(row, capture="b")], 727)
