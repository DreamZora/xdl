"""Check per-job effects and complete images, including failed or cancelled jobs."""
import unittest

from . import timeline
from .audit import audit


class Checks(unittest.TestCase):
    def test_footprints(self):
        reports = []
        for ids in (1, 2):
            rows, tags = timeline(ids)
            result = audit(rows, ids, tags)
            counts = result["coverage"]
            self.assertEqual(counts["interleaved_r_switches"], 207 if ids == 2 else 0)
            self.assertEqual(counts["reverse_b"], 34 if ids == 2 else 0)
            self.assertEqual(counts["aw_w_b"], 1)
            self.assertEqual(counts["ar_with_rlast"], 1)
            self.assertEqual(counts["second_w_before_first_aw"], 7)
            self.assertEqual(result["image"],
                             "b9f1b5b9c110d64d497f7fc3458068a24d3cf700ac9c25b2ca5259da98c4ca79")
            jobs = result["jobs"]
            reports.append(jobs)
            self.assertEqual(sum(j["bytes"] for j in jobs.values()), 1196)
            for key, n in [("read_reject", 32), ("early_read_error", 0),
                           ("write_reject", 64), ("early_write_error", 32),
                           ("cancel_r", 0), ("cancel_partial", 8), ("cancel_w", 0),
                           ("cancel_b", 32)]:
                self.assertEqual(jobs[key]["bytes"], n)
                self.assertEqual(jobs[key]["outcome"], "cancelled" if key.startswith("cancel") else "error")
        self.assertEqual(reports[0], reports[1])

    def test_reject_wrong_owner(self):
        from .faults import negative
        for ids in (1, 2):
            rows, tags = timeline(ids)
            failures = negative(rows, ids, tags)
            self.assertEqual(len(failures), 9)
            invisible = [k for k, v in failures.items() if v["invisible_to_pin_checks"]]
            self.assertEqual(invisible, ["same_id_writes" if ids == 1 else "cross_write",
                                         "stale_write"])
            tags[6] = None
            with self.assertRaisesRegex(ValueError, "sample 7 target_event"):
                audit(rows, ids, tags)

    def test_archived_profiles(self):
        import json
        from pathlib import Path
        from . import VECTORS
        from .faults import SOFTWARE, negative
        from .hardware import FAULTS
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertFalse(report["quick"])
        self.assertTrue({"interpreter", "orc"} <= set(report["tools"]))
        for ids in (1, 2):
            actual = report["profiles"][str(ids)]
            rows, tags = timeline(ids)
            for field, value in audit(rows, ids, tags).items():
                self.assertEqual(actual[field], value)
            self.assertEqual(actual["counterexamples"], negative(rows, ids, tags))
            self.assertEqual(actual["vectors_sha256"], VECTORS[ids])
            hw = actual["hardware"]
            self.assertEqual(hw["vectors_sha256"], VECTORS[ids])
            self.assertEqual(set(hw["targets"]), {"v", "sv", "rtlil", "gates"})
            for key, value in hw["mapping"]["sources"].items():
                self.assertEqual(report["fingerprints"][key], value)
            for key, (_, _, expected) in (SOFTWARE | FAULTS).items():
                self.assertEqual(actual["mutations"][key]["first_difference"], list(expected))
                if key in FAULTS:
                    self.assertEqual(hw["faults"][key]["first_difference"], list(expected))
