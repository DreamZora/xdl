"""Guard the benchmark against accepting stale builds as fast edits."""
import unittest

from .cases import workloads
from .edits import changes, check, compare, inventory


class Edits(unittest.TestCase):
    def test_sequence_and_dependency_scope(self):
        expected = {"counter": (1, 1), "adder65": (1, 1), "fifo2": (1, 1),
                    "pair": (5, 5), "uart": (2, 2), "rig": (11, 7)}
        for case in workloads():
            with self.subTest(case=case.name):
                sources = {p: p.read_text() for p in case.sources}
                steps = changes(case, sources)
                self.assertEqual([s[0] for s in steps],
                                 ["unchanged", "comment", "body", "error", "repair"])
                total, moved = expected[case.name]
                self.assertEqual(len(inventory(case)), total)
                self.assertEqual(len(steps[1][3]), moved)
                self.assertEqual(steps[2][3], {case.top})
                self.assertEqual(steps[2][2], steps[4][2])
                self.assertEqual(steps[4][3], set())

    def test_failed_edit_requires_exact_source_and_no_artifact(self):
        text = "module\n  !missing_pin"
        row = dict(ok=False, error="f.xdl:2:4: E_NAME: unknown missing_pin")
        check(row, None, None, "f.xdl", text)
        for bad in (dict(sv="old"), dict(ok=True), dict(error="E_NAME: missing_pin"),
                    dict(error=row["error"].replace(":4:", ":3:"))):
            with self.assertRaises(ValueError):
                check(row | bad, None, None, "f.xdl", text)

    def test_healed_session_must_reuse_prior_success(self):
        case = next(c for c in workloads() if c.name == "uart")
        row = dict(ok=True, top=case.top, sv="rtl", rebuilt=[], reused=list(inventory(case)))
        check(row, case, set())
        for bad in (dict(rebuilt=[case.top]), dict(reused=[case.top] * 2), dict(sv="")):
            with self.assertRaises(ValueError):
                check(row | bad, case, set())

    def test_divergence_duplicates_and_wrong_line(self):
        self.assertEqual(compare("error", "f", "old", [None, "E"], [None, "E"]), "old")
        for label, cold, warm in (("repair", "new", "new"), ("body", "old", "old"),
                                  ("body", "new", "stale"), ("comment", "line1", "line1")):
            with self.assertRaises(ValueError):
                compare(label, "f", "old", [cold], [warm])
