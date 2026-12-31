"""Offline counterexamples for the reporting layer."""
from copy import deepcopy
import unittest

from .report import TARGETS, changes, collect, digest

FILES = {"a.xum": "r"}
LOC = dict(line=1, column=1, end_column=2)


def fixture():
    art = {t: "module" for t in TARGETS}
    unit = dict(format="xumi-ir-v1", module="A", parameters={},
                signals={"r": dict(width=3, role="register", at=LOC)})
    mapped = dict(module="A", source="a.xum", parameters={},
                  signals={"r": dict(msb=2, lsb=0, role="reg", source=LOC)})
    meta = dict(format="xumi-netmap-v1", top="A", timing_files=[], sources=digest(FILES),
                outputs={t: dict(sha256=h) for t, h in digest(art).items()},
                paths={"A": "A"}, definitions={"A": mapped})
    return art | dict(ir=unit, netmap=meta)


class Attribution(unittest.TestCase):
    def test_switch_and_correct_width(self):
        a = fixture()
        before = deepcopy(a)
        off, no_report = collect(a, FILES, {}, {}, False)
        on, result = collect(a, FILES, {}, {})
        self.assertIsNone(no_report)
        self.assertEqual(off, on)
        self.assertEqual(result["estimate"]["register_bits"], 3)
        self.assertEqual(before, a)

    def test_reject_stale_and_wrong_source(self):
        for fault in ("file", "image", "parameter", "output", "source", "alias"):
            a = fixture()
            m = a["netmap"]
            if fault == "file":
                m["sources"] = {}
            if fault == "image":
                m["images"] = dict(code="wrong")
            if fault == "parameter":
                m["definitions"]["A"]["parameters"] = {"N": 1}
            if fault == "output":
                a["v"] += "!"
            if fault == "source":
                m["definitions"]["A"]["signals"]["r"]["source"] = dict(LOC, line=2)
            if fault == "alias":
                m["paths"]["A.b"] = "A"
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                collect(a, FILES, {}, {})

    def test_no_false_edits_after_line_shift(self):
        original = collect(fixture(), FILES, {}, {})[1]
        moved = deepcopy(original)
        moved["inventory"]["A"]["r"]["at"][0] += 1
        delta = changes(original, moved)
        self.assertEqual(delta["edits"], {})
        self.assertEqual(delta["moved"], ["A.r"])
        moved["inventory"]["A"]["r"]["width"] = 4
        self.assertIn("A.r", changes(original, moved)["edits"])

    def test_reject_wrong_leaf_stale_output_and_padded_bank(self):
        from .report import attach

        outputs, report = collect(fixture(), FILES, {}, {})
        counts = {t: dict(raw_memory_bits=0, raw_flops=3, raw_read_ports=0,
                          raw_write_ports=0, mapped_flops=2) for t in TARGETS}
        live = attach(report, "A", "A", outputs, counts)
        self.assertEqual(live["measured"]["sv"]["post_minus_estimate"], -1)
        with self.assertRaisesRegex(ValueError, "mismatched synthesis root"):
            attach(report, "B", "A", outputs, counts)
        with self.assertRaisesRegex(ValueError, "stale"):
            attach(report, "A", "A", outputs | {"sv": "stale"}, counts)
        counts["rtlil"]["raw_write_ports"] += 1
        with self.assertRaisesRegex(ValueError, "port count"):
            attach(report, "A", "A", outputs, counts)
        report["paths"]["A.b"] = "B"
        with self.assertRaisesRegex(ValueError, "only leaf"):
            attach(report, "A", "A", outputs, counts)
