"""Keep the complete summary graph and unchanged 86c validation contracts."""
import gzip
import json
import unittest

from . import HERE, budget, check


def archive(name):
    return json.loads(gzip.decompress((HERE / f"{name}.json.gz").read_bytes()))


class Retention(unittest.TestCase):
    def test_all_shapes(self):
        result = check.verify(archive("checks"))
        self.assertEqual(sum(map(len, result.values())), 15)
        self.assertFalse(any(row["risk"] for group in result.values() for row in group.values()))

    def test_late_sibling_work_is_observable(self):
        data = archive("checks")
        data["counts"]["r6c"]["again_leaf"]["markers"].insert(1, "+SharedRam")
        with self.assertRaises(ValueError):
            check.verify(data)

    def test_no_missing_specialization(self):
        data = archive("checks")
        data["continuous"]["cases"]["parameter/512"]["runs"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete runs"):
            check.verify(data)

    def test_budget_and_cycle_routes(self):
        budget.verify(archive("budget"))

    def test_dropped_child_requires_rebuilding_its_parent(self):
        for n in ("32", "64"):
            data = archive("budget")
            data["cases"][n]["rows"]["left_swap"]["markers"].remove("+Bridge$P$1")
            with self.assertRaisesRegex(ValueError, "summary closure"):
                budget.verify(data)

    def test_failed_graph_cannot_be_published(self):
        data = archive("budget")
        data["cases"]["32"]["rows"]["restore"]["markers"] = ["?Top"]
        with self.assertRaisesRegex(ValueError, "summary closure"):
            budget.verify(data)

    def test_preserve_every_step_of_the_inner_path(self):
        data = archive("budget")
        row = data["cases"]["64"]["rows"]["left"]
        row["raw"] = row["raw"].replace(".a31 ", ".a32 ")
        with self.assertRaisesRegex(ValueError, "incomplete route"):
            budget.verify(data)

    def test_paired_feedback_includes_all_failed_edits_and_tails(self):
        from ..stage86reuse import EDITS
        from ..stage86reuse.__main__ import verify
        from . import PATCH

        report = verify(HERE / "results", patch=PATCH)
        self.assertTrue(report["passed"])
        for window in report["windows"]:
            for system in window["systems"].values():
                self.assertEqual(set(system["gains"]), set(EDITS))
                self.assertFalse(system["tail"])
                self.assertFalse(system["peak_risk"])
                self.assertEqual(len(system["steps"]), 11)
                for key in EDITS:
                    self.assertEqual(system["steps"][key]["cpu"]["status"], "faster")
