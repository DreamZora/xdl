"""Offline checks on the archived inputs, coverage, diagnostics and caller costs."""
import json
import unittest

from . import LIBRARY, REPORT, cases
from .__main__ import FORMATS, coverage, digest


class Delay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads(REPORT.read_bytes())
        cls.records = cls.archive["cases"]
        cls.cases = {c.name: c for c in cases()}

    def test_archive(self):
        self.assertEqual(self.archive["library"], digest(LIBRARY / "std/XDelay.xdl"))
        self.assertEqual(self.archive["formats"], list(FORMATS))
        self.assertEqual(self.cases.keys(), self.records.keys())
        self.assertEqual(len(self.cases), 22)
        self.assertEqual(sum(r["events"] for r in self.records.values()), 44694)
        for name, case in self.cases.items():
            row = self.records[name]
            self.assertEqual(row["costs"].keys(), FORMATS.keys())
            for key, value in coverage(case).items():
                self.assertEqual(row[key], value, (name, key))
            samples = len(case.rows) // (4 if case.top == "FrameTags" else 2)
            self.assertEqual(row["orc"], "E_TARGET: 132 > 128" if name == "probe-65-2" else samples)
            self.assertEqual(case.rows[0][1], {pin: "x" * width for pin, width in case.outputs.items()})
            self.assertEqual("mapped" in row, "import std.queues" in case.source)

    def test_state_input_cross_product(self):
        for depth in (1, 2, 3):
            rows = self.cases[f"probe-1-{depth}"].rows
            edges = [tuple(p[n] for n in ("rst", "advance", "valid_in", "data_in"))
                     for p, _ in rows if p["clk"]]
            transitions = set()
            for start in range(0, len(edges), 2 * depth + 2):
                self.assertEqual(edges[start], (1, 0, 0, 0))
                fill = edges[start + 1:start + depth + 1]
                self.assertTrue(all(p[:2] == (0, 1) for p in fill))
                transitions.add((tuple(p[2:] for p in fill), edges[start + depth + 1]))
                self.assertEqual(edges[start + depth + 2:start + 2 * depth + 2], [(0, 1, 0, 1)] * depth)
            self.assertEqual(len(transitions), 4 ** depth * 16)

    def test_delays(self):
        for name, row in self.records.items():
            if not name.startswith("probe-"):
                continue
            w, n = (row["params"][p] for p in ("W", "N"))
            self.assertEqual(row["notice"], (w, n) != (8, 2))
            self.assertEqual(row["state_bits"], (w + 1) * n)
            self.assertEqual(row["mapped"], ["line"])
            for cost in row["costs"].values():
                self.assertEqual(cost, dict(flops=(w + 1) * n, combinational=w, depth=1))
            for (p, before), (_, after) in zip(self.cases[name].rows[::2], self.cases[name].rows[1::2], strict=True):
                if p["rst"]:
                    self.assertEqual(after, dict(valid_out="0", data_out="0" * w))
                elif not p["advance"]:
                    self.assertEqual(after, before)
                if after["valid_out"] == "0":
                    self.assertEqual(after["data_out"], "0" * w)

    def test_frame_stalls(self):
        for depth in range(1, 5):
            for form in ("explicit", "packed", "generated"):
                row = self.records[f"frame-{form}-{depth}"]
                self.assertEqual(row["vectors"], self.records[f"frame-explicit-{depth}"]["vectors"])
                count = row["counts"]
                self.assertEqual(count["delivered"] + count["cancelled"], count["accepted"])
                self.assertEqual((count["wraps"], count["reset_stalled"]), (4, 1))
                self.assertGreater(count["blocked"], 160)
                self.assertGreater(count["bubbles"], 40)
                self.assertEqual(row["state_bits"], 28 if form == "explicit" else 4 + 6 * depth)
                chains = depth if form == "generated" else 1
                self.assertEqual(row["instances"], 0 if form == "explicit" else chains)
                for cost in row["costs"].values():
                    self.assertEqual(cost, dict(flops=4 + 6 * depth, combinational=15 + 5 * (chains - 1), depth=4))

    def test_sort_length_alignment(self):
        baseline = self.records["sort-explicit"]
        count = baseline["counts"]
        self.assertEqual((count["accepted"], count["delivered"], count["flushed"]), (613, 611, 2))
        self.assertEqual((count["lengths"]["0"], count["binary_patterns"]), (16, 511))
        for form in ("explicit", "direct", "packed", "mask"):
            row = self.records[f"sort-{form}"]
            self.assertEqual(row["vectors"], baseline["vectors"])
            self.assertEqual(row["state_bits"], 303)
            self.assertEqual(row["instances"], 32 + (form in ("packed", "direct")))
            for fmt, cost in row["costs"].items():
                change = {"explicit": 0, "direct": 4}.get(form, -8 if fmt == "gates" else -16)
                cells = baseline["costs"][fmt]["combinational"] + change
                self.assertEqual(cost, dict(flops=264, combinational=cells, depth=15 if fmt == "gates" else 25))

    def test_faults(self):
        errors = self.archive["errors"]
        for kind, part in (("depth", "N"), ("width", "W")):
            self.assertIn(f"E_PARAM: expected positive {part}, got 0", errors[kind])
            self.assertIn("DelayProbe.line (Probe.xdl:8:14)", errors[kind])
        self.assertIn("E_IMPORT: unbound library std.queues", errors["unbound"])
        self.assertIn("E_TYPE: expected Bit, got Uint(8) for line.advance at <root>/std/XDelay.xdl:4:36",
                      errors["advance"])
        for name, n, pin, expected, actual in (
                ("probe-8-2", 4, "valid_out", 0, 1), ("frame-packed-4", 7, "tag", 16, 1),
                ("sort-packed", 3, "valid_out", 0, 1)):
            fault = self.records[name]["mutation"]
            self.assertEqual(fault["message"],
                             f"E_MISMATCH: sample {n} phase=after signal={pin} expected={expected} actual={actual}")
            self.assertEqual(fault["pins"][pin]["first"], (n - 1) * (4 if pin == "tag" else 2) + 2)
