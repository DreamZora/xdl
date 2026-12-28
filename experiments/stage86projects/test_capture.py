from unittest import TestCase

from . import oracle


class Capture(TestCase):
    def test_events(self):
        rows = list(oracle())
        self.assertEqual(len(rows), 1034)
        self.assertEqual(rows[1]["expect"]["record_out"], 288)
        self.assertEqual(rows[2]["before"]["ready_in"], 1)
        self.assertEqual(rows[2]["expect"]["position"], 2)
        self.assertEqual(rows[2]["expect"]["record_out"], 288)
        for row in rows[4:6]:
            self.assertEqual(row["before"]["ready_in"], 0)
            self.assertEqual(row["before"], row["expect"])
        self.assertEqual(rows[6]["before"]["record_out"], 2136)
        self.assertEqual(rows[6]["expect"]["record_out"], 3790)
        self.assertEqual(rows[7]["expect"]["valid_out"], 0)
        self.assertEqual(rows[7]["expect"]["position"], 0)
        self.assertEqual(rows[-1]["before"]["record_out"], 2**18 - 1)
        self.assertEqual(rows[-1]["expect"]["valid_out"], 0)

    def test_edits(self):
        traces = [list(oracle(**args)) for args in
                  ({}, dict(strict=True), dict(image=True), dict(invert=True))]
        self.assertEqual([t[1]["expect"]["record_out"] for t in traces], [288, 0, 0, 289])
        for trace in traces:
            self.assertEqual([r["inputs"] for r in traces[0]], [r["inputs"] for r in trace])
        self.assertEqual([sum(r["expect"]["valid_out"] for r in t[9:-1]) for t in traces],
                         [610, 606, 609, 610])
