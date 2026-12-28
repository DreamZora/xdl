"""Offline integrity checks against both 101-round captures."""
from copy import deepcopy
from datetime import datetime
import unittest

from ..stage86edits import FORMAL, STEPS, SYSTEMS
from . import HERE
from .__main__ import verify
from .report import validate_order


class Windows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first = verify(HERE / "first")
        cls.repeat = verify(HERE / "repeat")
        cls.rows = cls.first["systems"]["r6c"]["rows"]
        cls.expected = {(r["step"], r["mode"]): r["response"] for r in cls.rows}

    def test_two_windows(self):
        first, repeat = self.first["host"], self.repeat["host"]
        self.assertEqual((first["cpu"], repeat["cpu"]), (10, 12))
        self.assertLess(datetime.fromisoformat(first["end"]), datetime.fromisoformat(repeat["start"]))
        for name in SYSTEMS:
            a, b = self.first["systems"][name], self.repeat["systems"][name]
            for key in ("replies", "manifest", "outputs"):
                self.assertEqual(a[key], b[key])
            self.assertEqual(len(a["rows"]), 3*(1+2*FORMAL*len(STEPS)))

    def reject(self, rows, message):
        with self.assertRaisesRegex(ValueError, message):
            validate_order(rows, FORMAL, self.expected)

    def test_missing_repair_or_wrong_label(self):
        self.reject(self.rows[:-1], "missing response")
        rows = self.rows.copy()
        rows[0], rows[1] = rows[1], rows[0]
        self.reject(rows, "bad order")

    def test_same_pid_and_changed_ready_time(self):
        rows = self.rows.copy()
        rows[1] = dict(rows[1], pid=rows[0]["pid"])
        self.reject(rows, "mixed PIDs")
        index = next(i for i, r in enumerate(rows) if r["mode"] == "hot" and
                     r["label"] == "probe" and r["step"] == "check")
        rows = self.rows.copy()
        rows[index] = deepcopy(rows[index])
        rows[index]["trace"][0] += 1
        self.reject(rows, "changed V1 session")

    def test_different_reply_or_mixed_control(self):
        rows = self.rows.copy()
        rows[0] = dict(rows[0], response=self.expected["error", "hot"])
        self.reject(rows, "changed RC2 bytes")
        rows[0] = dict(self.rows[0], trace=[])
        self.reject(rows, "instrumented control")
