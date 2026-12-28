"""Cross-check both clocks and reject changes to counts, frames and process identity."""
from copy import deepcopy
from datetime import datetime
import gzip
import json
import unittest

from ..stage86edits import FORMAL, STEPS, SYSTEMS
from . import HERE, PHASES
from .__main__ import verify
from .report import phases, validate


class Details(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first = verify(HERE / "first")
        cls.repeat = verify(HERE / "repeat")
        cls.system = cls.first["systems"]["r6c"]
        cls.rows = cls.system["rows"]
        cls.probe = {r["step"]: r for r in cls.rows if r["label"] == "probe"}
        baseline = HERE.parent / "stage86edits/rc2/samples.json.gz"
        cls.reference = json.loads(gzip.decompress(baseline.read_bytes()))["systems"]["r6c"]

    def test_two_windows(self):
        a, b = self.first["host"], self.repeat["host"]
        self.assertEqual((a["cpu"], b["cpu"]), (10, 12))
        self.assertLess(datetime.fromisoformat(a["end"]), datetime.fromisoformat(b["start"]))
        for system in SYSTEMS:
            left, right = self.first["systems"][system], self.repeat["systems"][system]
            self.assertEqual(len(left["rows"]), 3*(1+FORMAL*len(STEPS)))
            for field in ("manifest", "replies", "outputs"):
                self.assertEqual(left[field], right[field])

    def test_error_repair(self):
        error = phases("r6c", self.probe["error"])
        repair = phases("r6c", self.probe["repair"])
        self.assertEqual((error["publish"], error["release"], error["step"]), (0, 0, 0))
        self.assertGreater(repair["release"], 0)
        self.assertGreater(repair["step"], 0)
        self.assertEqual((repair["drop_def"], repair["drop_plan"], repair["expansion"]), (0, 0, 0))

    def test_missing_or_phantom_boundary(self):
        for step, phase in (("leaf", "cached_cones"), ("port", "drop_plan"), ("image", "drop_def"),
                            ("error", "retire"), ("repair", "inline"), ("repeat", "step")):
            row = deepcopy(self.probe[step])
            row["trace"][4][PHASES.index(phase)] ^= 1
            with self.assertRaisesRegex(ValueError, "coverage"):
                phases("r6c", row)

    def test_lost_time(self):
        row = deepcopy(self.probe["image"])
        row["trace"][3][PHASES.index("schedule")] += 1
        with self.assertRaisesRegex(ValueError, "interval"):
            phases("r6c", row)

    def reject(self, rows, message):
        with self.assertRaisesRegex(ValueError, message):
            validate("r6c", dict(self.system, rows=rows), self.reference, FORMAL)

    def test_missing_repair(self):
        self.reject(self.rows[:-1], "missing step")

    def test_pid_or_instrumented_control(self):
        row = self.rows[0]
        self.reject([dict(row, pid=self.rows[1]["pid"]), *self.rows[1:]], "sessions")
        self.reject([dict(row, trace=[]), *self.rows[1:]], "instrumented control")

    def test_wrong_reply(self):
        self.reject([dict(self.rows[0], response=self.probe["error"]["response"]), *self.rows[1:]],
                    "unexpected reply")
