"""Validate replay summaries and regenerate the complete stimulus without EDA tools."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.project.manifest import digest
from ..stage36a.oracle import word
from ..stage39b.shared import prepare
from . import HERE, LINKS, MODEL, PACKAGE, inputs


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE / "results.json").read_bytes())

    def test_provenance(self):
        report = self.report
        with TemporaryDirectory() as folder:
            work = Path(folder)
            prepare(work, 256, manual=True)
            for key, value in inputs(work).items():
                self.assertEqual(report[key], value)
            for name, expected in report["inputs"].items():
                self.assertEqual(digest(work / name), expected)
        self.assertEqual(report["model"], MODEL)
        for name, expected in report["files"].items():
            self.assertEqual(digest(PACKAGE / name), expected)
        old = json.loads((HERE.parent / "stage52mapping/results.json").read_bytes())
        self.assertEqual(report["artifacts"], old["cases"]["ram-hard"]["artifacts"])

    def test_coverage(self):
        report = self.report
        self.assertEqual(report["interpreter"], dict(engine="interpreter", checked=28637, events=28638,
                                                     status="ok"))
        self.assertEqual(report["verified"], dict(binding="checked", checked=28637, events=28638,
                                                 pins=dict(checked=11, mismatches=[], status="passed")))
        self.assertEqual(set(report["rejected"]),
                         {"edge.jsonl", "truncated.jsonl", "partial.jsonl", "events.jsonl"})
        self.assertEqual(set(report["cases"]), {"normal", "RADDR", "WADDR", "MASK"})
        for name, row in report["cases"].items():
            self.assertEqual(row["image_bits"], 4096)
            self.assertEqual(row["clocks"], dict(clk=dict(edge="rising", checked=9546)))
            self.assertEqual(row["binding"], "checked" if name == "normal" else "unchecked")
            self.assertEqual(row["status"], "passed" if name == "normal" else "failed")
            wrong = LINKS[3:5] if name == "RADDR" else []
            self.assertEqual(row["pins"], dict(status="failed" if wrong else "passed",
                                               mismatches=wrong, checked=11))
        self.assertIsNone(report["cases"]["normal"]["first"])
        self.assertEqual(report["cases"]["normal"]["mismatches"], 0)

    def test_live_substitutions(self):
        expected = (0xcafe & 0xff00) | (word(97) & 0xff)
        for name, count, n, want, got in (
            ("MASK", 13068, 785, expected, expected ^ 0x100),
            ("WADDR", 13598, 785, expected, word(97)),
            ("RADDR", 14744, 8, word(1), word(2)),
        ):
            row = self.report["cases"][name]
            self.assertEqual(row["mismatches"], count)
            self.assertEqual(row["first"], dict(event=n, port="q", expected=f"{want:016b}",
                                                actual=f"{got:016b}"))
