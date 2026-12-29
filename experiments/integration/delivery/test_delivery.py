from copy import deepcopy
import unittest

from ...stage82delivery import read
from ...stage88repeat import OLD
from .review import assess, primary, thirty


def sample():
    row = read(OLD / "2.json.gz")
    row["runs"] = {key: [deepcopy(v) for _ in range(5) for v in items]
                   for key, items in row["runs"].items() if key.endswith("/map")}
    # Only the environment and exact command structure are retained.
    for rows in row["runs"].values():
        for index, turn in enumerate(rows):
            for commands in turn["values"].values():
                for v in commands.values():
                    v.update(wait=0, wall=1_000_000, cpu_ns=900_000+index)
    return row


class Supplemental(unittest.TestCase):
    def test_wait_limit_cannot_be_diluted(self):
        row = sample()
        self.assertTrue(assess(row, "map", 1)["quiet"])
        turns = row["runs"]["n4b/map"]
        self.assertEqual(primary(row)["runs"]["n4b/map"], turns[:6])
        for index, turn in enumerate(turns):
            turn["values"]["R"]["map"]["wait"] = 10_000 if index < 6 else 0
        self.assertFalse(assess(row, "map", 1)["quiet"])
        for index, turn in enumerate(turns):
            turn["values"]["R"]["map"]["wait"] = 12_500 if index >= 6 else 0
        self.assertFalse(assess(row, "map", 1)["quiet"])

    def test_require_all_real_observations(self):
        for variant in ("missing", "duplicate", "order", "affinity", "command"):
            row = sample()
            turns = row["runs"]["n4b/map"]
            if variant == "missing":
                turns.pop()
            elif variant == "duplicate":
                turns[-6:] = turns[:6]
            elif variant == "order":
                turns[-1]["order"] = "BAR"
            elif variant == "affinity":
                turns[-1]["values"]["B"]["v"]["private_core"] = False
            else:
                del turns[-1]["values"]["R"]["reordered"]
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                assess(row, "map", 1)

    def test_ordered_supplemental_range_is_only_descriptive(self):
        values = [[100, v, 100] for v in range(114, 84, -1)]
        result = thirty(values)
        self.assertEqual(result["rank_10_21"], [.94, 1.05])
        self.assertEqual(result["band_vs_105"], "touch_or_cross")
        self.assertEqual(thirty([[100, 90, 100]]*30)["band_vs_105"], "below")
        self.assertEqual(thirty([[100, 106, 100]]*30)["band_vs_105"], "above")
        self.assertEqual(thirty([[100, 105, 100]]*30)["band_vs_105"], "touch_or_cross")

    def test_nearest_rank_tail_and_both_directions(self):
        values = [[100, 100, 100]]*26 + [[100, v, 100] for v in (95, 105, 110, 200)]
        checked = thirty(values)
        self.assertEqual(checked["p50_p95"]["B"], [100, 110])
        self.assertEqual((checked["low"], checked["high"]), (1, 3))
        self.assertFalse(checked["risk"] or checked["tail"])
        self.assertTrue(thirty(values[:-2]+[[100, 111, 100]]*2)["tail"])
        self.assertTrue(thirty([[100, 106, 100]]*30)["risk"])
        with self.assertRaises(ValueError):
            thirty(values[:6])


class Direction(unittest.TestCase):
    def test_require_all_windows_and_both_clocks(self):
        from ...stage88release.review import metric
        from .review import direction

        def measured(case):
            return metric(case), case

        equal = measured([[100, 100, 100]]*6)
        fast = measured([[100, 92, 100]]*6)
        slow = measured([[100, 111, 100]]*6)
        few = measured([[100, 111, 100]]*4 + [[100, 100, 100]]*2)
        self.assertEqual(direction([fast]*4), "faster")
        self.assertFalse(fast[0]["equivalent"])
        self.assertEqual(direction([slow]*4), "slower")
        self.assertEqual(direction([equal]*4), "equivalent")
        self.assertEqual(direction([fast]*3+[slow]), "uncertain")
        self.assertEqual(direction([slow]*3+[few]), "uncertain")


class InputIdentity(unittest.TestCase):
    def test_same_semantics_but_distinct_builds(self):
        from ...stage82delivery import read
        from . import HERE, validate

        for name, production in (("results", False), ("production", True)):
            data = read(HERE / name / "controls.json.gz")
            validate(data, production=production)
            with self.assertRaises(ValueError):
                validate(data, production=not production)
            data["systems"]["r8"]["replies"]["netmap"]["both"][2] += " "
            with self.assertRaises(ValueError):
                validate(data, production=production)


class Archive(unittest.TestCase):
    def test_all_windows_and_decisions(self):
        from .review import HERE, inspect, read

        path = HERE / "production"
        summary = inspect(path)
        self.assertEqual(summary["memory"], [])
        self.assertEqual(summary["netmap"]["selected"], 2)
        self.assertEqual(summary["map"]["selected"], 2)
        self.assertTrue(summary["netmap"]["passed"])
        self.assertFalse(summary["map"]["passed"])
        self.assertEqual(list(summary["netmap"]["directions"].values()), ["faster"]*18)
        self.assertEqual({k for k, v in summary["map"]["directions"].items() if v == "uncertain"},
                         {"r6c/map/emit", "r6c/map/verify", "n4b/map/emit"})
        self.assertEqual(list(summary["map"]["directions"].values()).count("faster"), 9)
        self.assertEqual(len(summary["map"]["stops"][1]), 12)
        for reason in summary["map"]["stops"][1].values():
            self.assertEqual(reason, ["wall equivalence", "cpu_ns equivalence"])
        rows = read(path / "summary.json.gz")["paths"]["map"]["groups"][1]["supplemental"]
        self.assertTrue(all(item["band_vs_105"] == "below" and not item["tail"]
                            for metrics in rows.values() for samples in metrics.values() for item in samples))
