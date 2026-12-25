from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .cases import pack, prepare, workloads

FROZEN = {
    "counter": (24578, "dc90680306e0eef68feabb9b6da844012cd24fc16ba4d26372f6b51ada38cfc1"),
    "adder65": (12802, "b26d83057c618016d6265e23acaa10a97588db42acf7c07aef565627cc1fae96"),
    "fifo2": (49154, "7c09000290465fab7a32700f614fefa1a67690beb9730328ea09ed1467ef675e"),
    "pair": (16960, "2020d99539f3d3dfcc15e180ec5a6b7091c1d58f849f9bf1553384bfc3e70c17"),
    "uart": (20485, "61717e3a914d397cc55d0a4a2e2aa74b1e24250ecec518da40ab946b5e919959"),
    "rig": (6152, "a62199474c1d5eca66409c190d197e97aecd171fcd0d7547abeb9cdf5666a1df"),
}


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
