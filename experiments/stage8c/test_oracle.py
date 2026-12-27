"""Check the queue model from hand-selected edge sequences."""
import unittest

from . import Design, TRAFFIC, designs
from .oracle import Calendar, workload


class Reference(unittest.TestCase):
    def test_twins_release_and_old_values(self):
        c = Calendar(Design("Twins"))
        c.restart()
        c.repeat(2, 1, 1, 1, 1, 7)
        self.assertEqual(c.oracle.outputs(), dict(offered=1, prior=0, recent=0, total=0, previous=0))
        c.tick(1, 1, 1, 1, 7)
        self.assertEqual(c.oracle.outputs(), dict(offered=2, prior=1, recent=7, total=7, previous=0))
        c.tick(1, 1, 1, 1, 253)
        self.assertEqual(c.oracle.outputs(), dict(offered=3, prior=2, recent=253, total=4, previous=7))
        c.restart()
        self.assertEqual(c.oracle.outputs(), dict(offered=1, prior=0, recent=0, total=0, previous=0))

    def test_two_edges_each_way(self):
        c = Calendar(Design("EventBridge", 1, 1))
        c.restart()
        for n in range(1, 10):
            c.tick(1, 1, 1, 1)
            ready = int(n in (4,))
            self.assertEqual(c.oracle.outputs(), dict(ready_in=ready, valid_out=int(n == 7)), n)
        c.tick(1, 1, 1, 1)
        self.assertEqual(c.oracle.outputs()["ready_in"], 1)
        self.assertEqual((c.oracle.pushed, c.oracle.popped), (1, 1))

    def test_full_and_simultaneous(self):
        c = Calendar(Design("AsyncFifo", 8, 4))
        c.restart()
        c.repeat(4, 1, 1)
        for i in (11, 22, 33, 44):
            c.tick(1, 0, 1, 0, i)
        c.repeat(2, 0, 1, 0, 0)
        self.assertEqual(c.oracle.outputs(), dict(ready_in=0, valid_out=1, data_out=11))
        c.tick(1, 1, 1, 1, 55)
        self.assertEqual(list(c.oracle.queued), [22, 33, 44])
        c.repeat(2, 1, 0, 1, 0, 55)
        self.assertEqual(c.oracle.outputs()["ready_in"], 1)
        c.tick(1, 1, 1, 1, 55)
        self.assertEqual(list(c.oracle.queued), [33, 44, 55])
        c.restart(simultaneous=True)
        self.assertEqual(c.oracle.totals["cancelled"], 3)
        self.assertEqual(c.oracle.outputs(), dict(ready_in=0, valid_out=0, data_out=0))

    def test_inventory_and_progress(self):
        inventory = list(designs())
        self.assertEqual(len(inventory), 12)
        for d in inventory:
            if not d.depth:
                continue
            _, report = workload(d)
            self.assertEqual(report["totals"]["cancelled"], 2*d.depth)
            self.assertEqual(report["totals"]["delivered"], 1 + 257*d.depth)
            self.assertGreaterEqual(report["totals"]["blocked_input"], 32)
            self.assertGreaterEqual(report["totals"]["blocked_output"], 32)
            for row, schedule in zip(report["streams"], TRAFFIC, strict=True):
                self.assertEqual((row["source"], row["destination"], row["phase"]), schedule)
                activity = row["activity"]
                self.assertEqual(activity["accepted"], 64*d.depth)
                self.assertEqual(activity["delivered"], 64*d.depth)
                self.assertEqual(bool(activity.get("simultaneous")), schedule != (4, 6, 1))
