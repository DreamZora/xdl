"""Check the four archived SDC failures without requiring external EDA tools."""
import json
import unittest

from .faults import ARCHIVE, CORNERS


class QueueFaults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        report = json.loads(ARCHIVE.read_bytes())
        cls.related, cls.reviewed = report["related"], report["reviewed"]

    def test_views_and_diagnostics(self):
        self.assertEqual(self.related["mapped"], self.reviewed["mapped"])
        self.assertNotEqual(self.related["sdc"], self.reviewed["sdc"])
        for design, expected in ((self.related, dict(reset="E_COVERAGE", local="E_COVERAGE", budget="E_DELAY")),
                                 (self.reviewed, dict(swap="E_COVERAGE"))):
            self.assertEqual({name: row["code"] for name, row in design["edits"].items()}, expected)
            self.assertCountEqual(design["views"], CORNERS)
            for view in design["views"].values():
                self.assertCountEqual(view["cases"], expected)

    def test_local_and_reset_cuts_and_same_count_swap(self):
        reset = ["tx_rst g81/D max", "tx_rst g81/D min"]
        local = ["g80/Q g81/D max", "g80/Q g81/D min"]
        restored = ["g93/Q g90/D max", "g93/Q g90/D min"]
        swap = self.reviewed["edits"]["swap"]
        self.assertEqual(swap["added"], self.related["edits"]["local"]["added"])
        self.assertEqual(swap["removed"], ["set_false_path -from [get_pins {g93/CLK}] -to [get_pins {g90/D}]"])
        for corner in CORNERS:
            view = self.related["views"][corner]
            self.assertEqual(view["observed"], 154)
            for name, lost in (("reset", reset), ("local", local)):
                self.assertEqual(view["cases"][name], dict(observed=152, lost=lost, restored=[], changed={}))
            view = self.reviewed["views"][corner]
            self.assertEqual(view["observed"], 150)
            self.assertEqual(view["cases"]["swap"], dict(observed=150, lost=local, restored=restored, changed={}))

    def test_one_bit_tighter_at_all_corners(self):
        edit = self.related["edits"]["budget"]
        self.assertEqual(edit["added"], [edit["removed"][0].replace("0.150000", "0.250000")])
        for view in self.related["views"].values():
            case = view["cases"]["budget"]
            self.assertEqual((case["observed"], case["lost"], case["restored"]), (154, [], []))
            self.assertEqual(list(case["changed"]), ["g81/Q queued[1] max"])
            before, after = [list(map(float, row.split())) for row in case["changed"]["g81/Q queued[1] max"]]
            self.assertEqual(before[0], after[0])
            self.assertGreater(after[2], 0)
            for index in (1, 2):
                self.assertAlmostEqual(before[index]-after[index], 1e-10, delta=1e-15)
