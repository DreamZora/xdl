from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .cases import FROZEN, EXTENDED, pack, prepare, vectors, workloads


class Cases(unittest.TestCase):
    def test_full_inventory(self):
        self.check_suite(FROZEN, workloads())

    def test_extended_inventory(self):
        self.assertTrue(FROZEN.keys().isdisjoint(EXTENDED))
        self.check_suite(EXTENDED, workloads("extended"))

    def check_suite(self, frozen, cases):
        self.assertEqual(list(frozen), [c.name for c in cases])
        with TemporaryDirectory() as name:
            for case in cases:
                count, rust, rtl, digest = prepare(case, Path(name))
                self.assertEqual(frozen[case.name], (count, digest))
                self.assertEqual(count + 1, len(rust.splitlines()))
                self.assertEqual(count, len(rtl.splitlines()))
                self.assertNotIn(b"expect", (Path(name) / "inputs.jsonl").read_bytes())

    def test_repeated_reset_and_live_backpressure(self):
        pipe = workloads("extended")[0]
        rows = list(vectors(pipe))
        self.assertIsNone(rows[0][1])
        self.assertEqual(rows[101][1], rows[100][2])
        self.assertEqual(sum(p["rst"] for p, _, _ in rows), 64)
        # ready_in can change without a state transition when the sink unblocks.
        self.assertTrue(any(p["ready_out"] and before["ready_in"] and not old["ready_in"]
                            for (_, _, old), (p, before, _) in zip(rows, rows[1:])))

    def test_no_implicit_truncation_or_silent_missing_pin(self):
        for pins in (dict(a=2), dict(a=True), dict(b=1), dict(a=-1), {}):
            with self.assertRaises(ValueError):
                pack(dict(a=1), pins)
