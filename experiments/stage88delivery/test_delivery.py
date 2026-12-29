from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage82delivery import read
from ..stage88release.prepare import save
from ..stage88release.recheck import FIRST
from . import LIMIT, screen, selection
from .review import audit


def survey():
    value = read(FIRST / "series/1.json.gz")["preflight"]
    for part in value["windows"]:
        for sample in part["samples"]:
            sample.update(load1=1, unreadable=0, processes={})
        for cpu in ("10", "12", "26", "28"):
            part["ticks"][cpu] = dict(total=500, idle=451)
    return value


class Gate(unittest.TestCase):
    def test_fixed_cpu_and_strict_limits(self):
        env = survey()
        self.assertTrue(screen(env, 0)["ready"])
        part = env["windows"][2]
        part["ticks"]["26"]["idle"] = 450
        self.assertFalse(screen(env, 0)["ready"])
        self.assertTrue(screen(env, 1)["ready"])
        sample = part["samples"][-1]
        sample["load1"] = 8
        self.assertFalse(screen(env, 1)["ready"])
        sample.update(load1=0, processes={"ld": 1})
        self.assertFalse(screen(env, 1)["ready"])
        sample["unreadable"] = 1
        with self.assertRaises(ValueError):
            selection([env] * LIMIT, 1)

    def test_no_selecting_a_later_quiet_preflight(self):
        good = survey()
        bad = deepcopy(good)
        bad["windows"][0]["samples"][2]["load1"] = 9
        self.assertTrue(selection([bad, good], 0)[-1]["ready"])
        self.assertFalse(selection([bad] * LIMIT, 0)[-1]["ready"])
        for probes in ([], [bad], [bad, good, bad], [bad] * LIMIT + [good]):
            with self.subTest(count=len(probes)), self.assertRaises(ValueError):
                selection(probes, 0)

    def test_no_reusing_88c_or_mixing_programs(self):
        stamp = dict(programs={"A": "a", "B": "b"}, controls="c", peak="d")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in (1, 2):
                env = survey()
                env["windows"][0]["samples"][0]["load1"] = i
                save(root / f"probe-{i}-1.json.gz", env)
                save(root / f"{i}.json.gz", dict(**stamp, preflight=env, runs={"index": i}))
            pair, _ = audit(root, stamp)
            self.assertEqual(len(pair), 2)
            for field in stamp:
                with self.subTest(field=field), self.assertRaises(ValueError):
                    audit(root, {**stamp, field: "other"})
            row = pair[1]
            for field, value in (("runs", pair[0]["runs"]), ("preflight", pair[0]["preflight"]),
                                 ("runs", read(FIRST / "series/2.json.gz")["runs"])):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    (root / "2.json.gz").unlink()
                    save(root / "2.json.gz", {**row, field: value})
                    audit(root, stamp)


class Records(unittest.TestCase):
    def test_frozen_delivery(self):
        from . import GENERATION, HERE
        from .review import inspect

        root = HERE / "results"
        report = inspect(root, GENERATION)
        self.assertEqual([len(w) for w in report["preflights"]], [1, 1])
        self.assertTrue(all(p[0]["ready"] for p in report["preflights"]))
        self.assertFalse(report["quiet"])
        self.assertFalse(report["timing_eligible"])
        self.assertEqual(report["generation_stops"], [])
        self.assertEqual(set(report["stops"]), {
            "n4b/map/emit", "r6c/map/reordered", "r8/map/emit", "r8/map/verify", "r8/map/reordered",
        })
        checked = read(root / "review.json.gz")
        self.assertEqual(len(checked["history_stops"]), 26)
        self.assertEqual(checked["prior_recheck"]["denied"], 1)
        self.assertEqual(len(checked["overlap"]["first_only"]), 21)
        self.assertEqual(checked["overlap"]["repeat_only"], [])
        self.assertEqual(len(checked["overlap"]["shared_reasons"]), 5)
        for window in checked["observed"]["windows"]:
            self.assertGreater(window["max_wait_fraction"], .01)
            self.assertLess(window["peak_load"], 8)
            self.assertEqual(window["tools"], [])
            for key, groups in window["results"].items():
                for metric in ("wall", "cpu_ns"):
                    expected = "faster" if key.endswith("/netmap") else "equivalent"
                    self.assertTrue(groups["delivery"][metric][expected])

    def test_no_extra_probes_even_after_second_window(self):
        from . import GENERATION, HERE, inputs
        from ..stage88release.recheck import baseline
        import shutil

        _, stamp, _ = inputs(GENERATION, baseline()[0])
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "archive"
            shutil.copytree(HERE / "results", root)
            save(root / "probe-2-3.json.gz", survey())
            with self.assertRaisesRegex(ValueError, "extra or incomplete"):
                audit(root, stamp)
