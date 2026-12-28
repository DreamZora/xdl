"""The offline review must retain failures, artifacts and both full windows."""
from copy import deepcopy
import unittest

from ..stage82delivery import read
from . import HERE
from .review import check, timed_windows, verify_profile

RESULTS = HERE / "results"


class Evidence(unittest.TestCase):
    def test_full_ledger(self):
        self.assertIsInstance(check(RESULTS), list)

    def test_missing_or_corrupted_observation(self):
        original = read(RESULTS / "peak.json")
        for key in ("mutation", "priority", "rss", "format", "receipt", "stage", "identity"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                data = deepcopy(original)
                row = data["systems"]["n4b"]
                if key == "mutation":
                    del data["mutations"]["gates_missing"]
                elif key == "priority":
                    data["mutations"]["wires"] = data["mutations"]["overridden"]
                elif key == "rss":
                    row["peak_kib"]["base"]["verify"] = 0
                elif key == "format":
                    del row["files"]["gates"]
                elif key == "receipt":
                    row["receipt"]["trial"] = ""
                elif key == "stage":
                    del row["profile"]["trial"]["gates"]
                elif key == "identity":
                    data["programs"]["trial"] = data["programs"]["trial-probe"]
                verify_profile(data)

    def test_swapped_reference_or_hidden_error(self):
        original = [read(RESULTS / f"{n}.json.gz") for n in (1, 2)]
        memory = read(RESULTS / "rss.json.gz")
        summary = read(RESULTS / "summary.json")
        for key in ("order", "binary", "tail", "error_path", "suppressed_stop"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                pair = deepcopy(original)
                report = deepcopy(summary)
                if key == "order":
                    pair.reverse()
                elif key == "binary":
                    pair[1]["binaries"].reverse()
                elif key == "tail":
                    item = report["results"]["r6c"]["delivery"]["wall"]
                    item["repeated_tail"] = not item["repeated_tail"]
                elif key == "error_path":
                    del pair[1]["runs"]["r6c"][0]["values"]["B"]["duplicate"]
                elif key == "suppressed_stop":
                    report["stop"] = [["bad", "decision"]]
                timed_windows(pair, memory, report)
