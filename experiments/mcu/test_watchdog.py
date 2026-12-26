"""Independent cycle landmarks for the APB watchdog."""
import unittest

from .watchdog import IDLE, Model, suite


class WatchdogTests(unittest.TestCase):
    def test_deadline_collision_and_one_cycle_reset(self):
        rows, report = suite()
        self.assertEqual((len(rows), report["accesses"]), (597, 40))
        self.assertEqual(report["pulses"], [18, 36, 42])
        for n in report["pulses"]:
            self.assertEqual(rows[n-1][2]["wd_reset"], 0)
            self.assertEqual(rows[n-1][1]["wd_cause"], 1)
            self.assertEqual(rows[n][1]["wd_reset"], 0)
        reads = {i: old["prdata"] for i, (_, _, old) in enumerate(rows, 1)}
        self.assertEqual([reads[i] for i in (20, 22, 24, 28, 32, 39, 45)], [1, 0, 0, 1, 0, 1, 0])
        self.assertEqual(rows[332][2]["pslverr"], 0)  # Final-tick feed.
        self.assertEqual([reads[i] for i in (335, 595, 597)], [255, 0, 0])

    def test_bad_access_does_not_reload_or_disarm(self):
        rows, report = suite()
        self.assertEqual(report["errors"], [3, 18, *range(50, 67, 2)])
        self.assertEqual(rows[67][2]["prdata"], 65535)
        self.assertEqual(rows[69][2]["prdata"], 65535 - (70 - 47 - 1))
        for inputs, after, before in rows:
            for sample in (before, after):
                self.assertEqual(sample["pready"], 1)
                if not (inputs["psel"] and inputs["penable"]):
                    self.assertFalse(sample["pslverr"])
                if inputs["pwrite"] or sample["pslverr"] or not inputs["penable"]:
                    self.assertEqual(sample["prdata"], 0)

    def test_external_reset_cancels_a_simultaneous_programming_write(self):
        model = Model()
        write = dict(IDLE, psel=1, pwrite=1, pwdata=1, pstrb=15)
        model.step(write)
        model.step(dict(write, penable=1, rst=1))
        read = dict(IDLE, psel=1)
        self.assertEqual(model.step(read)[1]["wd_reset"], 0)
        self.assertEqual(model.step(dict(read, penable=1))[2]["prdata"], 0)
