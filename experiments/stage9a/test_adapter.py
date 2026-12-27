"""Offline checks. External tools are exercised by python3 -m experiments.stage9a."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from .adapter import parse
from .__main__ import check


class Evidence(unittest.TestCase):
    def test_reject_partial_or_faulty_logs(self):
        line = "matched 2 fast.min 2.00 fast.max 1.00 slow.min none slow.max none"
        log = f"worst slack 1.00\n{line}\n"
        result = parse(log)
        self.assertEqual((result["status"], result["missing"]),
                         ("incomplete", ["slow.min", "slow.max"]))
        for broken in (line, "worst slack 1.00\n", "Error: cannot load\n" + log, log * 2,
                       log.replace("slow.max", "slowXmax")):
            with self.assertRaises(ValueError):
                parse(broken)

    def test_archived_evidence_rejects_stale_views_and_bad_origins(self):
        saved = json.loads(Path(__file__).with_name("results.json").read_text())
        report = saved["initial"]
        check(report, 2)
        with self.assertRaisesRegex(ValueError, "slack_ns|worst_max_ns"):
            check(report, 1)
        broken = deepcopy(report)
        broken["binding"]["objects"]["demo.a"]["line"] += 1
        with self.assertRaisesRegex(ValueError, "demo.a"):
            check(broken, 2)
        broken = deepcopy(report)
        broken["cases"]["cut"]["missing"] = []
        with self.assertRaisesRegex(ValueError, "cut.missing"):
            check(broken, 2)


if __name__ == "__main__":
    unittest.main()
