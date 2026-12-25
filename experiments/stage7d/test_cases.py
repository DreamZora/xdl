from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .cases import FROZEN, pack, prepare, workloads

class Cases(unittest.TestCase):
    def test_full_inventory(self):
        self.assertEqual(list(FROZEN), [c.name for c in workloads()])
        with TemporaryDirectory() as name:
            for case in workloads():
                count, rust, rtl, digest = prepare(case, Path(name))
                self.assertEqual(FROZEN[case.name], (count, digest))
                self.assertEqual(count + 1, len(rust.splitlines()))
                self.assertEqual(count, len(rtl.splitlines()))
                self.assertNotIn(b"expect", (Path(name) / "inputs.jsonl").read_bytes())

    def test_no_implicit_truncation_or_silent_missing_pin(self):
        for pins in (dict(a=2), dict(a=True), dict(b=1), dict(a=-1), {}):
            with self.assertRaises(ValueError):
                pack(dict(a=1), pins)
