"""Offline negative controls for the soft multiplier's P&R archive."""
import unittest

from .check import load, verify


class PlacementTest(unittest.TestCase):
    def setUp(self):
        self.data, self.reports = load()
        self.key = "umul/fixed/71"
        self.row = self.data["routes"][self.key]
        self.report = self.reports[self.key]

    def reject(self, reason):
        with self.assertRaisesRegex(ValueError, reason):
            verify(self.data, self.reports)

    def test_missing_unfavorable_seed(self):
        del self.data["routes"]["umul/free/72"]
        self.reject("incomplete placement matrix")

    def test_swapped_locations_with_same_count(self):
        sites = self.report["logic_sites"]
        a, b = list(sites)[:2]
        sites[a], sites[b] = sites[b], sites[a]
        self.reject("different internal sites")

    def test_reused_bitstream(self):
        self.row["asc"] = self.data["routes"]["umul/fixed/41"]["asc"]
        self.reject("duplicate ASC")

    def test_dsp_instead_of_logic(self):
        self.data["mappings"]["smul/mapped"]["cells"]["SB_MAC16"] = 1
        self.reject("hard block")

    def test_interrupting_the_input_sweep(self):
        self.data["packed"][self.row["packed_v"]]["verilog_2005"] -= 1
        self.reject("incorrect packed replay")

    def test_missing_endpoint(self):
        pins = self.report["routed_register_inputs"]
        pins[self.row["timing"]["end"]].pop()
        self.reject("missing or extra data pin")

    def test_changed_constraint(self):
        clock, = self.report["fmax"].values()
        clock["constraint"] = 49
        self.reject("changed clock")

    def test_changed_route_delay(self):
        path, = [p["path"] for p in self.report["critical_paths"] if p["from"] == p["to"]]
        path[1]["delay"] += 0.2
        self.reject("frequency disagrees")

    def test_weakening_a_strict_run(self):
        self.row["strict"] = False
        self.reject("timing violation")
