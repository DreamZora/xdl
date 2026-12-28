from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage82delivery import read
from ..prepare import save
from . import FIRST, HERE, TOKEN, admission
from .review import difference, inspect


class Admission(unittest.TestCase):
    def test_fifteen_samples_inclusive_limit(self):
        env = read(FIRST / "series/1.json.gz")["preflight"]
        self.assertFalse(admission(env)["admitted"])
        for part in env["windows"]:
            for sample in part["samples"]:
                sample.update(load1=8, processes={}, unreadable=0)
        self.assertTrue(admission(env)["admitted"])
        for k, value in (("load1", 8.01), ("processes", {"vvp": 1}), ("unreadable", 1)):
            with self.subTest(k=k):
                prior = sample[k]
                sample[k] = value
                self.assertFalse(admission(env)["admitted"])
                sample[k] = prior

    def test_no_runs_after_denial(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            row = read(FIRST / "series/1.json.gz")
            env = row["preflight"]
            save(root / "gate1.json.gz", dict(controls=TOKEN, number=1, preflight=env, gate=admission(env)))
            self.assertEqual(inspect(root, write=True)["denied"], 1)
            save(root / "1.json.gz", row)
            with self.assertRaisesRegex(ValueError, "continued after denial"):
                inspect(root)

    def test_separate_item_and_reason_intersections(self):
        result = difference({"first": ["A"], "both": ["B", "C"], "shifted": ["A"]},
                            {"new": ["A"], "both": ["C"], "shifted": ["B"]})
        self.assertEqual(result, dict(first_only=["first"], repeat_only=["new"],
                                      shared=["both", "shifted"], shared_reasons={"both": ["C"]}))

    def test_recorded_denial(self):
        root = HERE / "results"
        result = inspect(root)
        self.assertEqual(result["denied"], 1)
        self.assertNotIn("shared", result)
        self.assertNotIn("stops", result)
        env = read(root / "gate1.json.gz")["preflight"]
        for part in env["windows"]:
            for sample in part["samples"]:
                self.assertLessEqual(sample["load1"], 8)
                self.assertEqual(sample["processes"], {"g++": 1, "ld": 1, "xmake": 1})
                self.assertEqual(sample["unreadable"], 0)
