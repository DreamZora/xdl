"""Offline review of the evidence without invoking a compiler or Yosys."""

from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import unittest

from ..stage36d.replay import four_source
from . import expected, stimuli

HERE = Path(__file__).resolve().parent


class ReportTests(unittest.TestCase):
    def test_cases_sources_vectors_and_first_differences(self):
        report = json.loads((HERE/"results.json").read_bytes())
        self.assertEqual(report["bench"], sha256((HERE/"check.sv").read_bytes()).hexdigest())
        self.assertNotEqual(report["compilers"]["baseline"], report["compilers"]["candidate"])
        self.assertTrue(report["tools"]["yosys"]["version"].startswith("Yosys 0.52 "))
        cases = report["cases"]
        self.assertEqual(len(cases), 18)
        for mode, writes, (w, d) in product(("rising", "falling", "none"), ("whole", "mask"),
                                           ((1, 1), (4, 3), (4, 4))):
            case = cases[f"{mode}-{writes}-{w}x{d}"]
            src = four_source(mode)
            if writes == "whole":
                src = src.replace("wdata, we, mask)", "wdata, we)")
            hashes = case["sha256"]
            self.assertEqual(hashes["Ram.xdl"], sha256(src.encode()).hexdigest())
            self.assertNotEqual(hashes["Base.il"], hashes["Trial.il"])
            groups = 4**(6 + int(writes == "mask") + int(mode != "none"))
            self.assertEqual(case["cycles"], 7 + 5*groups if w == 1 else 800)
            self.assertEqual(case["unknown_re"], groups//2 + 1 if w == 1 else 2)
            for fault, cycle in (("no_hold", 2), ("ignore_x", 4),
                                 ("opt_dff", 7 + 5*groups//2 if w == 1 else 797)):
                self.assertEqual(case["first"][fault], dict(cycle=cycle, expected="x"*w, actual="1"*w))
            if w == 4:
                args = mode, writes, w, d
                rows = expected(*args, stimuli(*args))
                packed = "".join("".join(pins)+"".join(values)+"\n" for pins, *values in rows)
                self.assertEqual(hashes["rows.bin"], sha256(packed.encode()).hexdigest())
        keys = ("cycles", "unknown_re", "different_post", "carried")
        self.assertEqual([sum(c[k] for c in cases.values()) for k in keys],
                         [931242, 92190, 87496, 43742])
