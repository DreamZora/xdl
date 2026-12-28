"""Independently verify the local release candidate, distinct from the mapping experiment."""
import json
import unittest
from unittest.mock import patch

from . import quiet
from .quiet import occupied

from .. import HERE, VERSIONS
from ..report import check


class ReleaseCandidateTests(unittest.TestCase):
    def test_initial_and_repeat(self):
        first = self.compare(HERE/"rc-repeat", HERE/"rc", "width.hot")
        second = self.compare(HERE/"rc-repeat/recheck", HERE/"rc/recheck", "error.fresh")
        self.assertLess(first["host"]["end"], second["host"]["start"])

    def compare(self, control_dir, release_dir, flagged, cpu=9):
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
            self.assertEqual(run["host"]["cpu"], cpu)
            self.assertEqual(run["feedback"], previous["feedback"])
            self.assertTrue(run["complete"])
            self.assertEqual(run["measurements"], 4244)
            self.assertEqual(len(run["cases"]), 21)
            for version in VERSIONS:
                final = run["checkpoints"][version][-1]
                self.assertEqual((final["edit"], final["rebuilt"], final["recovered"]), (1010, 1215, 101))
        for metric in ("response_ns", "checked_ns"):
            self.assertEqual([k for k, result in release["cases"].items() if result[metric]["review"]],
                             [flagged] if flagged else [])
            for key, result in release["cases"].items():
                self.assertLess(abs(result[metric]["paired_median_ratio"]-1),
                                control["cases"][key][metric]["paired_median_abs_change"])
        return release

    @patch.object(quiet, "sleep")
    @patch.object(quiet.os, "getloadavg", return_value=(4., 6., 8.))
    @patch.object(quiet, "ticks")
    def test_exclude_busy_sibling(self, ticks, load, sleep):
        ticks.side_effect = [{i: (0, 0) for i in range(4)},
                             {0: (100, 100), 1: (25, 100), 2: (93, 100), 3: (91, 100)}]
        self.assertEqual(quiet.select([[0, 1], [2, 3]], 22, 5)["cpu"], 2)

    @patch.object(quiet, "sleep")
    @patch.object(quiet.os, "getloadavg", return_value=(35., 30., 28.))
    @patch.object(quiet, "ticks")
    def test_relative_selection_is_not_quiet(self, ticks, load, sleep):
        ticks.side_effect = [{i: (0, 0) for i in range(4)},
                             {0: (95, 100), 1: (12, 100), 2: (40, 100), 3: (61, 100)}]
        pick = quiet.select([[0, 1], [2, 3]], 22, 0, allow_busy=True)
        self.assertFalse(pick["quiet"])
        self.assertEqual(pick["cpu"], 2)

    def test_auxiliary_capture(self):
        folder = HERE/"rc/aux"
        record = json.loads((folder/"core.json").read_bytes())
        self.assertEqual(record["limit"], 22)
        self.assertFalse(record["quiet"])
        self.assertEqual(len(record["cores"]), 16)
        best = min(record["cores"], key=lambda group: max(map(occupied, group.values())))
        self.assertEqual(record["pre"], best)
        self.assertEqual(record["quiet"], record["load1"] < 22 and max(map(occupied, best.values())) < .1)
        self.assertEqual(set(record["pre"]), {str(record["cpu"]), str(record["cpu"]+16)})
        for row in record["pre"].values():
            self.assertLessEqual(occupied(row), 1)
            self.assertGreaterEqual(occupied(row), 0)
        release = self.compare(HERE/"rc-repeat/aux", folder, None, record["cpu"])
        control = check(HERE/"rc-repeat/aux")
        for kind, data in (("control", control), ("release", release)):
            self.assertEqual(record[kind+"_sha256"], data["samples_sha256"])
            self.assertEqual(set(record[kind]), set(record["pre"]))
            for row in record[kind].values():
                self.assertGreater(row["total"], 0)
                self.assertLessEqual(row["idle"], row["total"])
                self.assertGreaterEqual(row["idle"], 0)
