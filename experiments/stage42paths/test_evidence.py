"""Offline invariants from target builds and negative cases."""
from collections import Counter
from copy import deepcopy
import json
import unittest

from . import HERE, compare, expected
from .audit import compare_rebuild, validate


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())
        cls.cases = {(row["depth"], row["variant"], row["image"]): row
                     for row in cls.report["cases"]}

    def test_fresh_implementations_and_limited_evidence(self):
        validate(self.report)
        rows = [t for row in self.report["cases"] for t in row["targets"].values()]
        self.assertEqual(Counter(t["status"] for t in rows),
                         {"over_capacity": 4, "missing_model": 6, "passed": 36})
        self.assertEqual(sum(len(t["sink_ps"]) for t in rows), 42*16)
        self.assertEqual(sum("trace_sha256" in t for t in rows), 40)
        self.assertEqual(len({t["bitstream_sha256"] for t in rows if "bitstream_sha256" in t}), 16)

    def test_no_stale_output_or_write_traffic_change(self):
        for d in (8, 256):
            a, old = expected(d, "original")
            b, new = expected(d, "edited")
            self.assertEqual([json.loads(r)["inputs"] for r in a.splitlines()],
                             [json.loads(r)["inputs"] for r in b.splitlines()])
            with self.assertRaisesRegex(ValueError, "expected 2 S 0000000000000000"):
                compare(old, new, "stale")
            self.assertEqual(sum(x != y for x, y in zip(old.splitlines(), new.splitlines(),
                                                       strict=True)), 10)
            for text, word in ((old, "0101101010010001"), (new, "0000000000000000")):
                self.assertEqual(text.splitlines()[4].split()[-1], word)

    def test_equal_counts_do_not_preserve_paths(self):
        changes = {}
        for (depth, variant, image), row in self.cases.items():
            if image != "original":
                continue
            edited = self.cases[depth, variant, "edited"]
            self.assertNotEqual(edited["output_sha256"], row["output_sha256"])
            self.assertEqual(edited["source_sha256"], row["source_sha256"])
            for target, before in row["targets"].items():
                after = edited["targets"][target]
                a, b = before["sink_ps"], after["sink_ps"]
                if a == b:
                    continue
                for key in ("logic", "ram", "ff"):
                    self.assertEqual(before[key], after[key])
                changes[depth, variant, target] = (sum(v != w for v, w in zip(a, b, strict=True)),
                                                    max(a), max(b))
        self.assertEqual(changes, {(8, "default_sv", "hx1k"): (14, 2653, 2968),
                                   (8, "default_il", "hx1k"): (10, 2975, 2653),
                                   (256, "forward_il", "ecp5_nobram"): (3, 3350, 3350)})

    def test_reject_coverage_loss(self):
        for target in ("hx1k", "ecp5", "ecp5_nobram"):
            broken = deepcopy(self.report)
            row = broken["cases"][-1]["targets"][target]
            row["sink_ps"].remove(min(row["sink_ps"]))
            with self.assertRaises(ValueError):
                validate(broken)

    def test_reject_promotions_and_wrong_implementation(self):
        for change in ("model", "capacity", "clock", "bytecode", "target"):
            with self.subTest(change=change):
                broken = deepcopy(self.report)
                row = broken["cases"][-1]
                if change == "model":
                    row["targets"]["ecp5"].update(status="passed", model="digital",
                                                  trace_sha256=row["trace_sha256"])
                elif change == "capacity":
                    broken["cases"][10]["targets"]["hx1k"].update(status="passed", placement="routed")
                elif change == "clock":
                    del broken["tools"]["hx1k"]["command"][-2:]
                elif change == "bytecode":
                    row["output_sha256"] = broken["cases"][-2]["output_sha256"]
                else:
                    row["targets"]["ecp5"] = row["targets"]["ecp5_nobram"]
                with self.assertRaises(ValueError):
                    validate(broken)

    def test_rebuild_does_not_waive_changed_paths_or_tools(self):
        newer = deepcopy(self.report)
        newer["tools"]["compilers"]["forward_il"] = "a"*64
        with self.assertRaises(ValueError):
            compare_rebuild(newer, self.report)
        for row in newer["cases"]:
            if row["variant"] == "forward_il":
                row["compiler_sha256"] = "a"*64
        self.assertEqual(compare_rebuild(newer, self.report), ["forward_il"])
        newer["cases"][-1]["targets"]["ecp5_nobram"]["sink_ps"][4] -= 1
        with self.assertRaisesRegex(ValueError, "hardware evidence changed"):
            compare_rebuild(newer, self.report)
