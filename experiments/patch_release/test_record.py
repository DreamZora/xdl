from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from . import HERE, REV, installation, modules, read
from .__main__ import COMPANION, INDEX, PACKAGE, SUMMARY, encode, index, verify_files


class PrivatePatch(TestCase):
    def test_missing_test_or_changed_declaration(self):
        build = read(HERE / "build.json")
        report = build["package"]
        installation(report, build["isolation"])
        self.assertEqual(len(modules()), build["python"]["static"]["modules"])
        changed = deepcopy(build["isolation"])
        changed["transcript"].pop()
        with self.assertRaisesRegex(ValueError, "isolation"):
            installation(report, changed)
        with self.assertRaisesRegex(ValueError, "installation"):
            installation(dict(report, commit=REV[::-1]), build["isolation"])

    def test_rewritten_index_cannot_approve_a_changed_download(self):
        report = {"files": {COMPANION: "1" * 64, PACKAGE: "2" * 64}}
        with TemporaryDirectory() as name:
            dest = Path(name)
            (dest / SUMMARY).write_bytes(encode(report))
            (dest / INDEX).write_bytes(index(report))
            (dest / COMPANION).write_bytes(b"replaced")
            (dest / PACKAGE).write_bytes(b"old")
            with self.assertRaisesRegex(ValueError, "archive"):
                verify_files(dest, report)
            (dest / INDEX).write_bytes(index({"files": {COMPANION: "0" * 64}}))
            with self.assertRaisesRegex(ValueError, "metadata"):
                verify_files(dest, report)


class FinalPerformance(TestCase):
    def test_no_individual_risk_or_unresolved_long_position_in_any_final_run(self):
        from .__main__ import timing
        report = read(HERE / SUMMARY)
        for name in timing.BLOCKS:
            r = report["performance"]["fixed"][name]
            self.assertEqual((r["requests"], r["observations"]), (21420, 88381368))
            for field in ("tail", "peaks", "long_slower", "long_not_faster"):
                self.assertFalse(r[field], (name, field))
        combined = report["performance"]["final"]
        self.assertEqual((combined["per_position"], combined["rank"]), (306, 291))
        self.assertEqual(set(combined["original"]), set(timing.SEVEN))
        self.assertFalse(combined["tail"] or combined["peaks"] or combined["counts"])
        self.assertEqual(report["performance"]["controls_per_run"], [229]*3)
