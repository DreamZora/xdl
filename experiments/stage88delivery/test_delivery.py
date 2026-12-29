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
