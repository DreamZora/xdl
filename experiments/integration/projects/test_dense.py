"""Exercise the offline checks with the archived two-program fixture only."""
import unittest

from ...stage83legacy import read
from ...stage86edits import RC2
from ...stage86first import HERE
from .dense import verify


class Dense(unittest.TestCase):
    def setUp(self):
        prior = read(HERE / "checks.json.gz")
        self.data = {key: prior["regular"][key] for key in ("fanout", "continuous")}
        self.compiler = self.data["fanout"]["programs"]["B"]
        cases = {width: dict(inputs=item["inputs"], replies={k: v["raw"] for k, v in item["rows"].items()})
                 for width, item in prior["eviction"].items()}
        self.data["budget"] = dict(programs=dict(rc2=RC2, candidate=self.compiler), cases=cases)

    def test_risk_survives_functional_success(self):
        runs = self.data["continuous"]["cases"]["parameter/512"]["runs"]
        trial = next(row for row in runs if row["label"] == "B")
        trial["samples"]["leaf"][1] *= 2
        summary = verify(self.data, self.compiler)
        self.assertEqual(len(summary["peak_kib"]), 15)
        self.assertEqual(summary["budget_steps"], 27)
        self.assertEqual(summary["risks"], ["parameter/512"])

    def test_wrong_budget_reply(self):
        rows = self.data["budget"]["cases"]["32"]["replies"]
        rows["left_swap"] = rows["right_swap"]
        with self.assertRaisesRegex(ValueError, "budget replay"):
            verify(self.data, self.compiler)

    def test_other_binary(self):
        self.data["budget"]["programs"]["candidate"] = RC2
        with self.assertRaisesRegex(ValueError, "budget replay"):
            verify(self.data, self.compiler)
