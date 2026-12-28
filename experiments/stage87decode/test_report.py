"""Recompute both windows, including failures and the separate short-session guard."""
from collections import Counter
import copy
from itertools import permutations
import unittest

from ..stage83legacy import read
from . import HERE, LENGTHS, alu, pipe
from .__main__ import labels
from .checks import wide
from .report import audit, audit_short, decide, distribution, trial, verify_controls, verify_samples


class Replay(unittest.TestCase):
    def test_pipeline_clock_and_pre_edge(self):
        rows = list(pipe(8, True, False))
        self.assertEqual(rows[0]["expect"], dict(valid_out=None, data_out=None))
        self.assertEqual(rows[1]["expect"], dict(valid_out=0, data_out=0))
        self.assertEqual(rows[2]["expect"], rows[1]["expect"])
        self.assertEqual(rows[7]["expect"], dict(valid_out=1, data_out=53))
        self.assertEqual(rows[7]["expect"]["data_out"], rows[4]["inputs"]["data_in"])
        implicit = list(pipe(6, False, False))
        self.assertNotIn("before", implicit[0])
        self.assertEqual(implicit[5]["before"], implicit[4]["expect"])
        self.assertEqual(implicit[5]["expect"]["data_out"], 53)

    def test_full_precision(self):
        rows = list(wide())
        self.assertEqual(rows[-1]["expect"]["data_out"], 2**129-1)
        self.assertEqual(rows[-1]["before"]["data_out"], 2**64)
        self.assertTrue(all(0 <= r["expect"]["y"] < 2**32 for r in alu(2500)))

    def test_order_and_pairing(self):
        group = ("base", "repeat", "fast")
        counts = Counter(tuple(k for k in labels("alu", i) if k in group) for i in range(1, 13))
        self.assertEqual(counts, dict.fromkeys(permutations(group), 2))
        self.assertEqual(distribution(list(range(1, 103)))["p95"], 97)
        result = trial(dict(base=[10, 20, 100], fast=[20, 4, 200], repeat=[9, 22, 101]))
        self.assertAlmostEqual(result["delta_pct"], 100)
        self.assertAlmostEqual(result["noise_pct"], 10)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = read(HERE / "samples.json.gz")
        cls.short = read(HERE / "short.json.gz")
        cls.result = audit(cls.main)

    def test_raw_evidence(self):
        self.assertEqual(self.result["timed_requests"], 4368)
        decisions = {k: v["decision"] for k, v in self.result["cases"].items()}
        self.assertTrue(all(d["faster"] for d in decisions.values()))
        self.assertEqual([k for k, d in decisions.items() if d["trial_pass"]], ["event"])
        self.assertEqual(decisions["alu"]["risks"], {"10": ["error"], "12": ["repair"]})
        self.assertEqual(decisions["pipe"]["orc_adjacent"], [])
        self.assertFalse(decisions["alu"]["orc_short_ok"])
        self.assertNotIn("orc_adjacent", decisions["event"])
        self.assertEqual(audit_short(self.short, self.main)["risks"], [["pipe", 10, "2"]])

    def test_adjacent_requires_both_interpreters_and_windows(self):
        windows = copy.deepcopy(self.result["cases"]["pipe"]["windows"])
        for w in windows.values():
            for length in LENGTHS[-2:]:
                for v in w["orc"][str(length)].values():
                    v["passed"] = True
        self.assertEqual(decide(windows)["orc_adjacent"], [[4096, 16384]])
        windows["10"]["orc"]["4096"]["llvm"]["passed"] = False
        self.assertEqual(decide(windows)["orc_adjacent"], [])

    def test_changed_program_or_incomplete_short(self):
        for fault in ("identity", "missing", "order"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                data = copy.deepcopy(self.short)
                if fault == "identity":
                    data["tools"]["fast"] = data["tools"]["probe"]
                elif fault == "missing":
                    data["samples"][0]["timings"].pop("repair")
                else:
                    data["samples"].reverse()
                audit_short(data, self.main)

    def test_missing_or_changed_measurement(self):
        for fault in ("phases", "rows", "jit", "wall", "order"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                data = copy.deepcopy(self.main)
                rows = data["samples"]
                probe = next(r for r in rows if r["label"] == "probe")
                if fault == "phases":
                    del probe["timings"]["2"]["phases"]["step"]
                elif fault == "rows":
                    probe["timings"]["error"]["rows"] += 1
                elif fault == "jit":
                    jit = next(r for r in rows if r["label"] == "jit_probe")
                    jit["timings"]["repair"]["jit"]["compile"] += 1
                elif fault == "wall":
                    rows[0]["timings"]["cold"]["wall"] -= 1
                else:
                    rows.pop()
                verify_samples(data)

    def test_same_wrong_result_and_divergence(self):
        for fault in ("input", "prefix", "phase", "location", "recovery", "duplicate"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                data = copy.deepcopy(self.main)
                if fault == "input":
                    data["inputs"]["pipe"]["same"] += 1
                for label, checks in data["checks"]["pipe"].items():
                    if fault == "prefix":
                        checks["1025"]["prefix"] = ""
                    elif fault == "phase":
                        checks["1024"]["diagnostic"]["event"]["phase"] = "after"
                    elif fault == "location":
                        checks["1025"]["diagnostic"]["primary"]["column"] += 1
                    elif fault == "recovery":
                        checks["1024"]["recovered"] = False
                    elif fault == "duplicate" and label == "fast":
                        del checks['1,"data_in":2']
                verify_controls(data)
