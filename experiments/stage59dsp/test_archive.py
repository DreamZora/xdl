"""Reconstruct coverage, cycle/area costs and observations without EDA tools."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

from ..stage53db.library import parameters, TIMING, PARAMS
from .internal import inventory
from .replay import BENCH, vectors, stimulus, MODEL


HERE = Path(__file__).resolve().parent
DATA = json.loads((HERE / "results.json").read_bytes())
CASES = DATA["cases"]


class RegisteredProduct(unittest.TestCase):
    def test_incomplete_models_cannot_inherit_boundary_passes(self):
        old = json.loads((HERE.parent / "stage53db/results.json").read_bytes())
        self.assertEqual({k for k, c in old["cases"].items() if c["added_stages"]}, CASES.keys())
        self.assertEqual(len(CASES), 6)
        for key, expected in (("modes", PARAMS), ("timings", TIMING), ("model", MODEL)):
            self.assertEqual(DATA["tools"][key], expected)
        for mode, row in CASES.items():
            params = parameters(row["code"])
            prev = old["cases"][mode]
            hidden = row["internal"]
            self.assertEqual(row["hashes"]["internal/test.asc"], prev["new_asc"])
            self.assertEqual(hidden["boundary"], prev["fresh"])
            self.assertEqual(hidden["boundary"]["scope"], "boundary_only")
            self.assertEqual(hidden["data_setup"], "uncovered")
            self.assertIsNone(hidden["minimum_period_ps"])
            self.assertEqual(hidden["rows"], dict(HOLD=148, SETUP=148, RECOVERY=8, REMOVAL=8, IOPATH=37))
            stages = 3 if "16X16_ALL" in mode else 2
            self.assertEqual(stages, prev["added_stages"])
            self.assertEqual(stages, row["stages"])
            self.assertEqual(params["A_SIGNED"], params["B_SIGNED"])
            self.assertEqual(params["A_SIGNED"], int("_S_" in mode))
            self.assertEqual(params["MODE_8x8"], int("8X8" in mode))
            layers = hidden["observable_stages"]
            self.assertEqual(len(layers), stages)
            self.assertEqual(layers[0], ["rA", "rB"])
            self.assertEqual(layers[-1], ["rG" if "8X8" in mode else "rH"])
            if stages == 3:
                self.assertEqual(layers[1], ["rG", "rJ", "rK"] if "_S_" in mode else ["rG"])
            self.assertCountEqual(hidden["missing"], [f"{a}->{b}" for i in range(stages-1)
                                                       for a in layers[i] for b in layers[i+1]])
        with self.assertRaisesRegex(ValueError, "unexpected timing arc"):
            inventory("CELL example\nPERIOD posedge:CLK 1:1:1\n", "example")

    def test_external_data_paths_and_resources(self):
        for mode, row in CASES.items():
            signed_wide = "_S_16X16" in mode
            extra = 16 * row["stages"]
            timed = row["external"]
            self.assertEqual(timed["arrivals"], extra + 16)
            self.assertEqual(timed["fabric_paths"], extra)
            self.assertEqual(timed["product_paths"], 280 if signed_wide else 204)
            self.assertIn(timed["ceil_ps"] - timed["period_ps"], (0, 1))
            self.assertEqual(timed["worst"]["ceil_ps"], timed["ceil_ps"])
            self.assertEqual(timed["slack_ps"], 20000 - timed["ceil_ps"])
            self.assertGreaterEqual(timed["slack_ps"], 0)
            self.assertEqual(timed["data_setup"], "met")
            for side in ("internal", "external"):
                placed = row["simulation"][side]["routed"]["cells"]
                lcs = 34 if side == "internal" else 34 + extra - int(signed_wide)
                self.assertEqual(placed, dict(ICESTORM_LC=lcs, SB_IO=34, SB_GB=2, SB_MAC16=1))
                mapped = dict(SB_MAC16=1, SB_DFFSR=32)
                if side == "external":
                    mapped["SB_DFF"] = extra
                self.assertEqual(row["simulation"][side]["mapped"]["cells"], mapped)
            self.assertNotEqual(row["hashes"]["internal/test.asc"], row["hashes"]["external/test.asc"])

    def test_stimulus_and_observations(self):
        inputs = list(stimulus())
        self.assertEqual(len({(a, b) for _, reset, a, b in inputs if not reset}), 65536)
        for name, row in CASES.items():
            sim = row["simulation"]
            data = "".join(vectors("_S_" in name, row["stages"])).encode()
            self.assertEqual(sim["vectors"], sha256(data).hexdigest())
            self.assertEqual(sim["bench"], sha256(BENCH.read_bytes()).hexdigest())
            self.assertEqual(sim["edges"], len(inputs))
            self.assertEqual(sim["pairs"], 65536)
            for side in ("internal", "external"):
                for step in ("mapped", "routed"):
                    self.assertEqual(sim[side][step]["observations"],
                                     3 * len(inputs) - 1 + 2 * sum(p for p, *_ in inputs))

    def test_missing_arc_and_bad_order_are_not_accepted(self):
        self.assertEqual(DATA["rejects"], dict(early="DIFF 9 after 0000 1ee1",
                         missing="missing or wrong DSP combinational delay",
                         stage="register reset, clock or alias", swap="wrong output order"))
