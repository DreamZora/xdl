from copy import deepcopy
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage82delivery import read
from . import HERE
from .review import check, evaluate, signals


class Paired(unittest.TestCase):
    folder = HERE / "results"

    def test_complete_pair(self):
        results = check(self.folder)
        self.assertEqual(results["stop"], read(self.folder / "summary.json")["stop"])
        self.assertIn(["n4b", "verify", "wall"], results["stop"])

    def test_input_and_window_identity(self):
        with TemporaryDirectory() as temp:
            other = Path(temp)
            for name in ("1.json.gz", "rss.json.gz", "summary.json"):
                (other / name).write_bytes((self.folder / name).read_bytes())
            second = read(self.folder / "2.json.gz")
            for change in ("order", "cpu", "source", "private", "input", "summary"):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    row = deepcopy(second)
                    run = row["runs"]["r6c"][0]
                    if change == "order":
                        run["order"] = "RBA"
                    elif change == "cpu":
                        row["cpu"] = 10
                    elif change == "source":
                        row["source"] = "0" * 64
                    elif change == "private":
                        run["values"]["B"]["gates"]["private_core"] = False
                    elif change == "input":
                        row["cases"]["n4b"]["controls"].clear()
                    else:
                        (other / "summary.json").write_text("{}")
                    (other / "2.json.gz").write_bytes(gzip.compress(json.dumps(row).encode()))
                    check(other)

    def test_additional_limits(self):
        summary = evaluate(self.folder)
        peaks = summary["results"]["r6c"]["verify"]["peak_kib"]
        peaks.update(A=1000, B=800, R=1010)
        v1, v2 = [w["results"]["r6c"]["verify"]["wall"] for w in summary["windows"]]
        v1.update(noise=1.10, ratio=1.10, tail=True)
        v2.update(noise=1.01, ratio=1.05, tail=False)
        baseline = signals(summary)
        key = ["r6c", "verify"]
        self.assertNotIn([*key, "memory target"], baseline["risks"])
        self.assertNotIn([*key, "wall"], baseline["risks"])
        self.assertIn([*key, "wall", [1]], baseline["tails"])
        peaks["B"] += 1
        self.assertIn([*key, "memory target"], signals(summary)["risks"])
        for fault in (dict(noise=1.101), dict(ratio=1.051), dict(tail=True)):
            v2.update(noise=1.01, ratio=1.05, tail=False)
            v2.update(fault)
            self.assertIn([*key, "wall"], signals(summary)["risks"])
