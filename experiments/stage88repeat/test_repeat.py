from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage82delivery import read
from ..stage88release.prepare import save
from . import OLD, admitted, frozen, screen
from .review import decide, dual, review


def historical(i):
    row = read(OLD / f"{i}.json.gz")
    row["runs"] = dual(row["runs"])
    return row


def measurements(row):
    for series in row["runs"].values():
        for turn in series:
            for phases in turn["values"].values():
                yield from phases.values()


class Windows(unittest.TestCase):
    def test_gate_uses_only_environment(self):
        good = dict(quiet=True, stops=["speed"])
        busy = dict(quiet=False, stops=[])
        self.assertEqual(decide([busy, good]), 2)
        self.assertIsNone(decide([busy]*3))
        for groups in ([good, busy], [busy, busy], [], [busy]*4):
            with self.assertRaises(ValueError):
                decide(groups)

    def test_strict_aggregate_wait_for_every_role(self):
        row = historical(2)
        self.assertFalse(screen(row, 1)["quiet"])
        for item in measurements(row):
            item.update(wall=10_000_000, wait=99_999)
        self.assertTrue(screen(row, 1)["quiet"])
        for turn in row["runs"]["n4b/map"]:
            turn["values"]["R"]["reordered"]["wait"] = 100_000
        env = screen(row, 1)
        self.assertEqual(env["max_wait_fraction"], .01)
        self.assertFalse(env["quiet"])

    def test_neither_version_nor_command_may_be_omitted(self):
        pair = [historical(i) for i in (1, 2)]
        self.assertFalse(admitted(pair))
        for key in ("role", "phase", "affinity", "wait"):
            broken = deepcopy(pair)
            row = broken[1]["runs"]["r8/map"][4]["values"]
            if key == "role":
                del row["R"]
            elif key == "phase":
                del row["B"]["verify"]
            elif key == "affinity":
                row["A"]["sv"]["affinity"] = [12, 28]
            else:
                row["B"]["map"]["wait"] = True
            with self.subTest(key=key), self.assertRaises(ValueError):
                admitted(broken)

    def test_old_timing_with_correct_binaries_is_not_a_new_observation(self):
        _, stamp = frozen()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            row = historical(1)
            row.update(**stamp, group=1)
            save(root / "1-1.json.gz", row)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                review(root)


class Archive(unittest.TestCase):
    def test_original_stops_and_fresh_observations(self):
        from . import HERE
        result = review(HERE / "results")
        self.assertEqual(result, read(HERE / "results/review.json.gz"))
        self.assertEqual(result["selected"], 3)
        self.assertFalse(result["equivalent"])
        self.assertEqual(len(result["previous"]), 5)
        self.assertEqual([len(g["stops"]) for g in result["groups"]], [3, 2, 1])
        for i, group in enumerate(result["groups"], 1):
            env = group["observed"]["windows"]
            self.assertEqual([w["quiet"] for w in env], [True, i == 3])
            self.assertEqual(group["quiet"], i == 3)
            self.assertTrue(all(not w["tools"] for w in env))
        last = result["groups"][-1]
        self.assertEqual(last["stops"], {"n4b/map/emit": ["wall equivalence", "cpu_ns equivalence"]})
        self.assertEqual(len(last["overlap"]["first_only"]), 4)
        self.assertEqual(last["overlap"]["repeat_only"], [])
        for i, window in enumerate(last["observed"]["windows"]):
            for field in ("wall", "cpu_ns"):
                value = window["results"]["n4b/map"]["emit"][field]
                self.assertFalse(value["risk"] or value["tail"])
                self.assertLess(value["bounds"][1], 1.05)
                self.assertEqual(value["bounds"][0] < .95, i == 0)
