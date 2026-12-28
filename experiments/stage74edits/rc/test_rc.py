"""Independently verify the local release candidate, distinct from the mapping experiment."""
import unittest

from .. import HERE, VERSIONS
from ..report import check


class ReleaseCandidateTests(unittest.TestCase):
    def test_initial_and_repeat(self):
        first = self.compare(HERE/"rc-repeat", HERE/"rc", "width.hot")
        second = self.compare(HERE/"rc-repeat/recheck", HERE/"rc/recheck", "error.fresh")
        self.assertLess(first["host"]["end"], second["host"]["start"])

    def compare(self, control_dir, release_dir, flagged):
        baseline = "5011bb6bf4b8302698572d7b216deaf83d9b51e46974fb496756e112115ea616"
        candidate = "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a"
        control = check(control_dir)
        release = check(release_dir)
        previous = check(HERE/"repeat")
        self.assertEqual(control["compilers"], dict(reference=baseline, candidate=baseline))
        self.assertEqual(release["compilers"], dict(reference=baseline, candidate=candidate))
        self.assertLess(control["host"]["start"], release["host"]["start"])
        self.assertNotEqual(control["samples_sha256"], previous["samples_sha256"])
        for run in (control, release):
            self.assertEqual(run["host"]["cpu"], 9)
            self.assertEqual(run["feedback"], previous["feedback"])
            self.assertTrue(run["complete"])
            self.assertEqual(run["measurements"], 4244)
            self.assertEqual(len(run["cases"]), 21)
            for version in VERSIONS:
                final = run["checkpoints"][version][-1]
                self.assertEqual((final["edit"], final["rebuilt"], final["recovered"]), (1010, 1215, 101))
        for metric in ("response_ns", "checked_ns"):
            self.assertEqual([k for k, result in release["cases"].items() if result[metric]["review"]],
                             [flagged])
            for key, result in release["cases"].items():
                self.assertLess(abs(result[metric]["paired_median_ratio"]-1),
                                control["cases"][key][metric]["paired_median_abs_change"])
        return release
