"""Audit archived topology, observed coverage, exceptions and true negative slack."""
from collections import Counter
import json
from pathlib import Path
import unittest

from xumi_tools.extensions import resolve
from extensions.ihp.sg13g2.engine.timing import LIBRARIES
from experiments.stage61inventory.test_inventory import oracle
from .__main__ import CORNERS, DESIGN, HERE, PKG, STATUSES, digest


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads((HERE/"results.json").read_bytes())
        cls.cases = cls.archive["cases"]

    def test_identity(self):
        self.assertEqual(self.archive["package"], resolve([PKG.resolve()], base=PKG.resolve()).lock())
        self.assertEqual(self.archive["models"], LIBRARIES)
        for path in self.archive["sources"]["files"]:
            self.assertEqual(digest(Path(path["path"])), path["sha256"])
        self.assertEqual(self.archive["budgets"], [
            dict(file=str(DESIGN/"budgets.xumt"), sha256=digest(DESIGN/"budgets.xumt"))])
        self.assertEqual(self.archive["relations"],
                         {k: digest(DESIGN/f"{k}.toml") for k in ("unknown", "reviewed", "related")})
        self.assertEqual(len({case["mapped"] for case in self.cases.values()}), 1)
        self.assertEqual(self.cases["related"]["sdc"], self.cases["unknown"]["sdc"])
        self.assertEqual(self.cases["related"]["views"], self.cases["unknown"]["views"])

    def test_actual_endpoints(self):
        resources = self.archive["resources"]
        self.assertEqual(Counter(resources["registers"].values()), {"rx_clk": 6, "tx_clk": 6})
        self.assertEqual(Counter(resources["sync_controls"].values()), {"tx_rst": 6, "rx_rst": 6})

        def logical(pin):
            if "/" not in pin:
                return pin
            row, = resources["aliases"][pin.split("/")[0]]
            return row["signal"].removeprefix("EventMeter.")

        pairs = [(logical(a), logical(b)) for a, b in resources["pairs"]]
        self.assertEqual(len(pairs), 62)
        self.assertCountEqual(pairs, list(oracle(True)))

    def test_observed_and_waived(self):
        self.assertEqual(self.cases.keys(), STATUSES.keys())
        for name, case in self.cases.items():
            self.assertEqual(case["status"], {0: "met", 1: "violated", 3: "unresolved"}[STATUSES[name]])
            self.assertEqual(len(case["unresolved"]), {"partial": 1, "unknown": 2}.get(name, 0))
            self.assertEqual(set(case["views"]), set(CORNERS))
            for index, corner in enumerate(CORNERS):
                view = case["views"][corner]
                self.assertEqual(view["waived"], {"reviewed": 4, "partial": 2}.get(name, 0))
                self.assertEqual(view["observed"] + view["waived"], 124)
                expected = {"setup": {"max": (14, 26, 47)[index]}, "hold": {"min": 10}}.get(name, {})
                self.assertEqual(view["violations"], expected)
                for mode in ("min", "max"):
                    self.assertEqual(float(view["worst"][mode]["slack_ns"]) < 0, mode in expected)

    def test_missing_and_stale(self):
        self.assertEqual(self.archive["errors"], {
            "ram": "memory timing arcs", "async_reset": "reset recovery/removal",
            "l0_reset": "E_TIMING_TARGET", "missing_io": "E_BUDGET", "missing_reset": "E_BUDGET",
            "wrong_reset_clock": "E_RESET", "unreviewed": "E_RELATION", "bad_cut": "E_WAIVER",
            "design.sdc": "E_STALE", "report.json": "E_STALE", CORNERS[0] + ".log": "E_STALE"})
