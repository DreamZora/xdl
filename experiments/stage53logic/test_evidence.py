"""Check all archived trials against the single-cycle oracle and physical endpoints."""
from hashlib import sha256
import json
import unittest

from . import BASE, COUNT, PREFIX, stimulus, trace
from .__main__ import FILES, PLANS, SELECTED, digest, load, locations, timing
from ..stage46h.device import vectors


class Logic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.reports = load()
        cls.cases = cls.data["cases"]

    def test_one_cycle_and_exhaustive(self):
        for mode in (1, 2):
            rows = list(trace(mode))
            self.assertEqual(len(rows), COUNT)
            # A reset on edge 6 cancels 0x8080, a reset on 9 cancels 0x807f.
            self.assertEqual([row[3] for row in rows[:10]], [
                0, 0, 0, 21, 65025 if mode == 1 else 1, 0, 0, 32895 if mode == 1 else 127, 0, 0])
            block = rows[len(PREFIX):]
            indices = [256*a + b for rst, a, b, _ in block[:-1] if not rst]
            self.assertEqual(sorted(indices), list(range(65536)))
            oracle = [int(s, 16) for s in vectors(mode == 2).splitlines()]
            self.assertEqual([r[3] for r in block[1:]], [oracle[i] for i in indices])

    def test_same_sources_and_gate_recovery(self):
        self.assertEqual(self.data["inputs"], {k: digest(p) for k, p in FILES.items()})
        old = json.loads(BASE.read_bytes())["tools"]
        self.assertEqual(self.data["tools"], {k: v for k, v in old.items() if k not in ("bench", "source")})
        self.assertEqual(set(self.cases), set(PLANS))
        expected = {m: sha256(stimulus(m).encode()).hexdigest() for m in (1, 2)}
        for name, row in self.cases.items():
            design, mode, kind = name.split("/")
            self.assertEqual(row["samples"], COUNT)
            self.assertEqual(row["vectors"], expected[int(mode)])
            self.assertEqual(row["cells"]["SB_DFFSR"], 32)
            self.assertLessEqual(set(row["cells"]), {"SB_DFFSR", "SB_LUT4", "SB_CARRY"})
            if kind == "recover":
                original = self.cases[f"{design}/{mode}/gates"]
                self.assertEqual(row["source"], original["source"])
                self.assertEqual(set(row["proofs"]), {"gates", "rtlil"})
                self.assertGreater(row["cells"]["SB_CARRY"], 0)
                self.assertNotIn("SB_CARRY", original["cells"])
            else:
                self.assertFalse(row["proofs"])

    def test_routed_pins_and_independent_seeds(self):
        self.assertEqual(set(self.reports), set(PLANS))
        self.assertEqual(sum(len(r) for r in self.reports.values()), 53)
        for name, row in self.cases.items():
            runs = row["runs"]
            plans = locations(name)
            self.assertEqual(set(runs), set(plans))
            self.assertEqual(set(self.reports[name]), set(plans))
            for label, (seed, temp) in plans.items():
                result = runs[label]
                report = self.reports[name][label]
                study = timing(report, 32, {})
                self.assertEqual((seed, temp), (result["seed"], result["starttemp"]))
                self.assertEqual(study, {k: result[k] for k in study})
                self.assertEqual(study["timed_registers"], 16)
                self.assertEqual(result["exit_code"], int(study["slack_ps"] < 0))
                used = {k: v["used"] for k, v in report["utilization"].items() if v["used"]}
                self.assertEqual(used, result["used"])
                self.assertEqual(set(used), {"ICESTORM_LC", "SB_IO", "SB_GB"})
            if name in SELECTED:
                chosen = "default" if SELECTED[name] is None else "seed41"
                self.assertEqual(runs[chosen]["exit_code"], 0)
                independent = [r for r in runs.values() if r["seed"] != 41]
                self.assertEqual(sorted(r["seed"] for r in independent), list(range(1, 11)))
                self.assertEqual(sum(r["exit_code"] == 0 for r in independent),
                                 7 if name == "explicit/2/recover" else 0)
