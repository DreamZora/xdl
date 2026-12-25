"""Reject inconsistent 7d.2 archives and separate kernel targets from output speed."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import summary_2f as report
from .measure import digest


class StageComparison(unittest.TestCase):
    saved = Path(__file__).resolve().parents[2] / "docs/measurements/stage-7d2f"

    def test_exact_threshold_and_matched_order(self):
        def gains(a, b):
            runs = {("rig", k): [dict(kernel_ns=n) for n in ns]
                    for k, ns in zip(report.BUILDS, (a, b))}
            return report.paired_gain(runs, "rig")

        self.assertEqual(gains([100, 100], [80, 80]), (0.2, 0))
        # A ratio of medians would give a different answer here.
        self.assertAlmostEqual(gains([10, 100, 1000], [8, 60, 900])[0], 0.2)
        with self.assertRaises(ValueError):
            gains([10], [10, 10])

    def test_archived_builds_rounds_and_bytes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in report.FILES:
                (root / name).parent.mkdir(exist_ok=True)
                (root / name).write_bytes((self.saved / name).read_bytes())
            manifest = report.load(self.saved / "manifest.json")
            index = root / "manifest.json"
            index.write_text(json.dumps(manifest))
            self.assertEqual(report.inventory(root), manifest["binaries"])
            name = "short-repeat.json"
            path = root / name
            meta = report.load(path)
            for field, value in (("rounds", 404), ("candidate", meta["baseline"]), ("cpus", [])):
                with self.subTest(field=field):
                    path.write_text(json.dumps(meta | {field: value}))
                    with self.assertRaisesRegex(ValueError, "archive"):
                        report.inventory(root)
                    manifest["files"][name] = digest(path)
                    index.write_text(json.dumps(manifest))
                    with self.assertRaisesRegex(ValueError, "round count|build or mode|host settings"):
                        report.inventory(root)

    def test_wrong_link_variant_is_not_a_valid_recheck(self):
        builds = report.inventory(self.saved)
        wrong = builds | {"new/sorted": builds["new/profile_replay"]}
        with redirect_stdout(StringIO()), self.assertRaisesRegex(ValueError, "ordinary probes"):
            report.layout(self.saved, wrong)
