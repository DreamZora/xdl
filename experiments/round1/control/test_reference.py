import unittest

from .reference import INPUTS, PREFIXES, directed, suite


class LaunchControl(unittest.TestCase):
    def test_config_snapshot_and_busy_rejection(self):
        rows, _ = suite()
        for edge in range(3, 11):
            out = rows[edge-1][1]
            self.assertEqual(out["launched"], int(edge == 3))
            self.assertEqual(out["active"], 0x3A)
            self.assertEqual(out["staged"], 0xB5 if edge < 5 else 0xC1)
        self.assertEqual(rows[10][1]["active"], 0xC1)

    def test_response_and_cancellation(self):
        rows, totals = suite()
        self.assertEqual([n for n, (_, out, _) in enumerate(rows[:len(directed())], 1)
                          if out["done"]], [9, 10, 22])
        self.assertEqual([n for n, (_, out, _) in enumerate(rows[:len(directed())], 1)
                          if out["failed"]], [13, 14])
        self.assertEqual(rows[17][2]["waiting"], 1)
        self.assertFalse(any(rows[17][1].values()))
        self.assertEqual(totals["starts"], sum(totals[k] for k in ("completed", "failed", "canceled")))
        self.assertGreater(totals["rejected"], 0)

    def test_all_controls_per_state(self):
        rows, _ = suite()
        checked = set()
        index = len(directed())
        for prefix in PREFIXES.values():
            for _ in range(128):
                index += 2 + len(prefix)
                pins, after, before = rows[index]
                checked.add((tuple(before.values()), tuple(pins[k] for k in INPUTS if k != "config_data")))
                self.assertLessEqual(after["busy"] + after["done"] + after["failed"], 1)
                self.assertLessEqual(after["waiting"], after["busy"])
                index += 1
        self.assertEqual(len(checked), 6 * 128)
        self.assertEqual(index, len(rows)-1)
