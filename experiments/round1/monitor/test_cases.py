import unittest

from .cases import CASES, monitor
from .properties import Difference


class Cases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = {key: spec.suite()[0] for key, spec in CASES.items()}

    def test_public_schedules(self):
        actual = {k: monitor(k, rows, rows) for k, rows in self.rows.items()}
        for name, measures in (
            ("irq", (767, 24, 15, 12, 3, 1)),
            ("fixed", (1767, 427, 1222, 1207, 15, 3)),
            ("rle", (2825, 394, 2557, 2554, 3, 2)),
        ):
            fields = ("traps", "irq", "exceptions", "cancelled_trap") if name == "irq" else (
                "accepted", "delivered", "cancelled", "max_wait")
            self.assertEqual((len(self.rows[name]), actual[name]["stalls"],
                              *(actual[name][f] for f in fields)), measures)

    def test_fields_and_phase(self):
        rows = self.rows["irq"]
        pins, after, before = rows[36]
        observed = list(rows)
        observed[36] = pins, {**after, "mcause": before["mcause"]}, before
        with self.assertRaises(Difference) as caught:
            monitor("irq", observed, rows)
        self.assertEqual(caught.exception.key, (37, "after", "mcause", 0x8000000b, 0))

    def test_missing_event_is_not_a_successful_prefix(self):
        with self.assertRaisesRegex(ValueError, "untriggered"):
            monitor("irq", self.rows["irq"][:20], self.rows["irq"][:20])

    def test_inactive_data_is_outside_event_scope(self):
        rows = self.rows["fixed"]
        pins, after, before = rows[1]
        self.assertEqual(after["valid_out"], 0)
        observed = list(rows)
        observed[1] = pins, {**after, "y": 1}, before
        self.assertEqual(monitor("fixed", observed, rows), monitor("fixed", rows, rows))

    def test_stream_timeout_without_pin_oracle(self):
        rows = self.rows["rle"][:2]
        inputs, _, empty = rows[1]
        ready = dict(inputs, ready_out=1, valid_in=0)
        # Both sources claim that a complete frame was accepted but never offered.
        bad = [rows[0], (inputs, empty, empty), (ready, empty, empty), (ready, empty, empty)]
        with self.assertRaisesRegex(ValueError, "inconclusive"):
            monitor("rle", bad[:3], bad[:3])
        with self.assertRaisesRegex(Difference, "4 drain"):
            monitor("rle", bad, bad)
