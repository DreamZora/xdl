"""Check the preregistered material independently of EDA tool availability."""
from collections import Counter
import json
import unittest

from experiments.stage57sta.reference import CORNERS, digest
from extensions.ihp.sg13g2.engine.timing import LIBRARIES
from .first import check
from .hardware import HERE
from .oracle import trace


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((HERE/"results.json").read_bytes())

    def test_precommit(self):
        manifest = HERE/"SHA256SUMS"
        self.assertEqual(digest(manifest), "950905d3a76ac2d3ac32d45024c877b9e02fe02bef320618504a08ad0c621240")
        for row in manifest.read_text().splitlines():
            checksum, name = row.split("  ")
            self.assertEqual(digest(HERE/name), checksum)
        first = json.loads((HERE/"first.json").read_bytes())
        self.assertEqual(check(first), self.record["budgets"])

    def test_logic(self):
        rows = list(trace())
        self.assertEqual(len(rows), 1554)
        self.assertEqual(len({tuple(i.values()) for i, _ in rows}), 64)
        logic = self.record["logic"]
        self.assertEqual(set(logic), {"clean", "priority", "polarity"})
        for name, (count, first) in dict(clean=(0, None), priority=(201, 5), polarity=(992, 2)).items():
            result = logic[name]
            self.assertEqual(result["events"], len(rows))
            self.assertEqual(result["errors"], count)
            self.assertEqual(result["first"]["event"] if count else result["first"], first)
            self.assertEqual(set(result["outputs"]), {"sv", "v", "rtlil", "gates"})
            for output in result["outputs"].values():
                self.assertEqual(sum(n for key, n in output["cells"].items() if "DFF" in key), 3)

    def test_physical(self):
        data = self.record["sta"]
        self.assertEqual(data["libraries"], LIBRARIES)
        state = data["resources"]
        self.assertEqual(Counter(state["sync_controls"].values()), {"clear_n": 1, "blank": 2})
        self.assertEqual(len(state["pairs"]), 10)
        self.assertEqual(set(data["views"]), set(CORNERS))
        for corner, view in data["views"].items():
            self.assertEqual(view["observed"], 20)
            self.assertEqual(set(view["worst"]), {"min", "max"})
            self.assertTrue(all(float(x) > 0 for x in view["worst"].values()), corner)
            self.assertEqual(len(view["changed"]), 2)
            self.assertEqual({p["end"] for p in view["changed"]},
                             {f"{reg}/D" for reg, reset in state["sync_controls"].items() if reset == "blank"})
            for path in view["changed"]:
                self.assertEqual((path["start"], path["mode"], path["status"]), ("blank", "max", "VIOLATED"))
                self.assertLess(float(path["slack_ns"]), 0)

    def test_diagnostics(self):
        diagnostic = self.record["sta"]["diagnostics"]
        for arm in ("scene", "reset"):
            self.assertEqual(set(diagnostic[arm]), {"drop", "swap", "invert"})
            self.assertIn("E_BUDGET", diagnostic[arm]["drop"])
        self.assertIn("E_RESET", diagnostic["scene"]["swap"])
        self.assertIn("E_BUDGET", diagnostic["scene"]["invert"])
        self.assertIn(":35: E_TIMING_TARGET", diagnostic["reset"]["swap"])
        self.assertIn(":56: E_TIMING_VALUE", diagnostic["reset"]["invert"])
        self.assertEqual(self.record["sta"]["dropped_l0"], {"scene": ["blank", "clear_n"], "reset": ["blank"]})
        for error in ("swap", "invert"):
            self.assertIn(f"reset-{error}.xdlt:2:", diagnostic["reset"][error])
