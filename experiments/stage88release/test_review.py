from copy import deepcopy
import unittest

from ..stage82delivery import read
from . import HERE
from .review import decide, inspect, metric, summarize, validate


class Criteria(unittest.TestCase):
    def test_speed_and_equivalence_are_different(self):
        equal = metric([[100, 100, 100]] * 6)
        fast = metric([[100, 90, 100]] * 6)
        self.assertFalse(equal["faster"])
        self.assertTrue(fast["faster"])
        self.assertFalse(fast["equivalent"])
        self.assertTrue(equal["equivalent"])
        # A tie in two of six rounds prevents a speed claim despite the median ratio.
        lost = metric([[100, 90, 100]] * 4 + [[100, 100, 100]] * 2)
        self.assertFalse(lost["faster"])
        row = dict(wall=equal, cpu_ns=equal)
        peak = dict(A=1000, B=800, R=1010)
        self.assertFalse(decide("map", "verify", peak, [row, row])["stop"])
        self.assertEqual(decide("netmap", "tables", peak, [row, row])["stop"],
                         ["wall speed", "cpu_ns speed"])

    def test_thresholds_and_repeated_tail(self):
        quiet = metric([[100, 80, 100]] * 6)
        signal = metric([[100, 80, 100]] * 5 + [[100, 111, 100]])
        first = dict(wall=signal, cpu_ns=quiet)
        second = dict(wall=quiet, cpu_ns=quiet)
        peak = dict(A=1000, B=800, R=1010)
        self.assertEqual(decide("netmap", "verify", peak, [first, second])["tails"], {"wall": [1]})
        self.assertFalse(decide("netmap", "verify", peak, [first, second])["stop"])
        peak["B"] += 1
        self.assertEqual(decide("netmap", "verify", peak, [first, first])["stop"],
                         ["peak target", "wall tail"])
        self.assertTrue(metric([[100, 85, 112]] * 6)["risk"])
        self.assertTrue(metric([[100, 106, 100]] * 6)["risk"])
        self.assertFalse(metric([[100, 95, 100]] * 6)["equivalent"])


class Archive(unittest.TestCase):
    root = HERE / "results"

    def test_programs_artifacts_and_first_error(self):
        data = read(self.root / "controls.json.gz")
        validate(data)
        for key in ("program", "reply", "trace", "source", "artifact"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                copy = deepcopy(data)
                system = copy["systems"]["n4b"]
                if key == "program":
                    copy["build"]["programs"]["B"] = copy["build"]["programs"]["A"]
                elif key == "reply":
                    system["replies"]["netmap"]["both"][2] += " "
                elif key == "trace":
                    for row in system["coverage"].values():
                        row["gates_cells"][1] = 0
                elif key == "source":
                    system["args"][0] = "other.xdl"
                else:
                    system["files"]["gates"]["sha256"] = "0" * 64
                validate(copy)

    def test_archive(self):
        inspect(self.root)

    def test_incomplete_series(self):
        series = self.root / "series"
        pair = [read(series / f"{i}.json.gz") for i in (1, 2)]
        rss = read(series / "rss.json.gz")
        for key in ("missing", "order", "identity", "affinity", "peak"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                windows, memory = deepcopy((pair, rss))
                row = windows[0]["runs"]["r8/netmap"][0]
                if key == "missing":
                    del row["values"]["A"]["tables"]
                elif key == "order":
                    row["order"] = "BRA"
                elif key == "identity":
                    windows[1]["controls"] = "wrong"
                elif key == "affinity":
                    row["values"]["B"]["broken-gates"]["private_core"] = False
                else:
                    memory["runs"]["n4b/map"][0]["values"]["R"]["verify"] = 0
                summarize(windows, memory, rss["controls"])
