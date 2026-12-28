from copy import deepcopy
import unittest

from ..stage79events import read
from ..stage79events.report import paired
from . import HERE
from .inputs import LENGTHS, pipeline
from .report import summarize, verdict
from .series import series


class Contract(unittest.TestCase):
    def test_pipeline(self):
        rows = list(pipeline())
        self.assertEqual(len(rows), 16384)
        self.assertEqual({r["expect"]["data_out"] for r in rows}, set(range(4)))
        self.assertTrue(any(a["inputs"]["clk"] == b["inputs"]["clk"]
                            and a["inputs"]["rst_n"] and not b["inputs"]["rst_n"]
                            and a["expect"]["data_out"] != b["expect"]["data_out"]
                            for a, b in zip(rows, rows[1:])))

    def test_windows(self):
        same = paired([dict(A=100, B=100, R=100)]*12, True)
        fast = paired([dict(A=100, B=80, R=101)]*12, True)
        row = dict(excluded=[], stats=dict(trial=dict(kernel=fast, thread=fast, rss=same)))
        other = deepcopy(row)
        self.assertEqual(verdict([row], "trial"), "uncertain")
        self.assertEqual(verdict([row, other], "trial"), "faster")
        other["stats"]["trial"]["thread"] = same
        self.assertEqual(verdict([row, other], "trial"), "uncertain")
        other["stats"]["trial"]["thread"] = fast
        other["stats"]["trial"]["rss"]["tail_review"]["R"] = True
        self.assertEqual(verdict([row, other], "trial"), "uncertain")
        other["excluded"] = ["host-load"]
        self.assertEqual(verdict([row, other], "trial"), "uncertain")


class Archive(unittest.TestCase):
    def test_archive(self):
        data = series()
        self.assertEqual(set(data["verdict"]), set(LENGTHS))
        self.assertEqual(data["selected"], 4)
        self.assertEqual([g["eligibility"]["eligible"] for g in data["groups"]],
                         [False, False, False, True])
        self.assertEqual(data["verdict"], dict(short="faster", full="faster", capture="faster",
                                              pipeline="uncertain"))

    def test_tamper(self):
        for target in ("source", "count", "position", "fault", "clock"):
            row = read(HERE/"1.json.gz")
            runs = row["runs"]["full"]
            trial = runs[0]["values"]["B"]
            if target == "source":
                row["builds"]["B"]["sources"]["src/project.rs"] = "other"
            if target == "count":
                trial["checked"] -= 1
            if target == "position":
                runs.pop()
            if target == "fault":
                row["faults"]["short"]["A"] = "wrong event"
            if target == "clock":
                trial["thread"] = trial["cpu_ns"]*2
            with self.subTest(target=target), self.assertRaises(ValueError):
                summarize(row)
