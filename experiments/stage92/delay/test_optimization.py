"""The new pairing supplements rather than replacing the original delay matrix."""
import json
import unittest

from . import REPORT, probe
from .__main__ import BOUNDARIES, FORMATS, OPTIMIZED, coverage, digest


class BoundedDelay(unittest.TestCase):
    def test_widths_costs_and_first_oversize_value(self):
        report = json.loads((OPTIMIZED / "results.json").read_bytes())
        self.assertEqual(report["original"], digest(REPORT))
        self.assertEqual(report["library"], digest(OPTIMIZED / "std/XDelay.xdl"))
        rows = report["cases"]
        self.assertEqual(set(rows), {f"probe-{w}-{n}" for w, n in BOUNDARIES})
        self.assertEqual(len(rows), 10)
        self.assertEqual(sum(r["events"] for r in rows.values()), 2404)
        for w, n in BOUNDARIES:
            case = probe(w, n)
            row = rows[case.name]
            for key, value in coverage(case).items():
                self.assertEqual(row[key], value, (case.name, key))
            size = (w + 1) * n
            self.assertEqual(row["state_bits"], size)
            self.assertEqual(row["mapped"], ["line"])
            self.assertEqual(row["costs"], {fmt: dict(flops=size, combinational=w, depth=1)
                                            for fmt in FORMATS})
            for check, temp in [(row, size), (row["previous"], size + w + 1)]:
                self.assertEqual(check["widths"], dict(stages=size, shifted=temp, widest=temp))
                first = size if size > 128 else temp
                self.assertEqual(check["orc"], f"E_TARGET: {first} > 128" if first > 128
                                 else len(case.rows) // 2)

    def test_newly_executable_cases_are_bounded_by_the_real_state(self):
        rows = json.loads((OPTIMIZED / "results.json").read_bytes())["cases"]
        added = {name for name, row in rows.items()
                 if type(row["orc"]) is int and type(row["previous"]["orc"]) is str}
        self.assertEqual(added, {"probe-64-1", "probe-65-1", "probe-127-1",
                                 "probe-63-2", "probe-31-4", "probe-15-8"})
        rejected = {name for name, row in rows.items() if type(row["orc"]) is str}
        self.assertEqual(rejected, {"probe-128-1", "probe-64-2", "probe-42-3"})
