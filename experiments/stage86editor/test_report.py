"""Recompute the archive and exercise stale editor, source and timing counterexamples."""
import unittest

from xumi_tools.coverage import decode
from xumi_tools.project import digest
from . import FLIP, IO, LEAF, ORIGINAL, PLUS, expected_trace
from .review import RESULTS, review


class PipeAdd(unittest.TestCase):
    def setUp(self):
        self.report = decode(RESULTS.read_bytes())
        self.steps = {row["name"]: row for row in self.report["shared"]["history"]}

    def test_complete(self):
        self.assertEqual(digest(RESULTS),
                         "1279a449c96842e9b0e36c05e94d7cddfff1255709d92f798f36dc16b1b10a76")
        self.assertEqual(review(self.report), dict(accepted=11, stale_lock=12, E_NAME=3,
                         E_COMB_LOOP=1, E_IMPORT=1, E_TIMING_TARGET=2))

    def test_startup_wrap_and_carry(self):
        # The last pair is (15, 15). The final rising edge publishes its result.
        for leaf, first, last in ((ORIGINAL, 0, 30), (PLUS, 1, 15), (FLIP, 8, 22)):
            sums = [r["after"]["sum"] for r in expected_trace(leaf)[:-1]]
            self.assertEqual(sums[:5], [None, None, None, first, first])
            self.assertEqual(len(sums), 514)
            self.assertEqual(sums[-1], last)

    def test_previous_location(self):
        moved = self.steps["moved_error"]["notices"][LEAF]
        moved["diagnostics"] = self.steps["missing"]["notices"][LEAF]["diagnostics"]
        with self.assertRaisesRegex(ValueError, "wrong first error"):
            review(self.report)

    def test_wrong_priority(self):
        self.steps["both"]["notices"][IO]["diagnostics"] = (
            self.steps["timing"]["notices"][IO]["diagnostics"])
        with self.assertRaisesRegex(ValueError, "stale diagnostic"):
            review(self.report)

    def test_flat_binding_not_package_access(self):
        self.steps["wrong_scope"]["project"]["rejection"] = ""
        with self.assertRaisesRegex(ValueError, "scope leaked"):
            review(self.report)

    def test_failed_write(self):
        self.steps["loop"]["project"]["lock"] = self.steps["increment"]["project"]["lock"]
        with self.assertRaisesRegex(ValueError, "published lock"):
            review(self.report)

    def test_old_result_after_recovery(self):
        self.steps["invert_msb"]["trace"] = self.steps["increment"]["trace"]
        with self.assertRaisesRegex(ValueError, "wrong event sequence"):
            review(self.report)

    def test_timing_rebind_and_undo(self):
        before = self.steps["undo_leaf"]["artifacts"]
        undo = self.steps["undo_timing"]["artifacts"]
        self.assertEqual(undo, self.steps["initial"]["artifacts"])
        self.assertEqual({k for k in undo if undo[k] != before[k]}, {"netmap", "timing"})
        self.steps["undo_timing"]["cache"]["timing_rebound"] = False
        with self.assertRaisesRegex(ValueError, "wrong invalidation"):
            review(self.report)
