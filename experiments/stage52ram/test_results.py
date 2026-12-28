"""Offline comparison with both earlier archives and the logical array."""
import gzip
from hashlib import sha256
import json
import unittest

from . import CASES, DEPTHS, HERE, hash_text, vectors
from .__main__ import references, summary
from .faults import predictions
from .layout import COUNT
from .replay import compare


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_bytes())
        cls.ecp, cls.before, cls.sources = references()

    def test_build_and_capacity(self):
        self.assertEqual(self.sources, self.data["sources"])
        self.assertEqual(self.data["tools"], self.before["tools"])
        self.assertEqual(set(self.data["cases"]), set(self.ecp))
        self.assertEqual(set(self.data["compilers"]), {"default", "forward_sv", "forward_il"})
        self.assertEqual(len(set(self.data["compilers"].values())), 3)
        failed = {k: v["LC"] for k,v in self.before["cases"].items() if v["placement"] == "failed"}
        self.assertEqual(self.data["overcapacity"], failed)
        self.assertEqual(len(failed), 4)
        for d, v, k in CASES:
            row, archive = self.data["cases"][k], self.before["cases"][k]
            self.assertEqual(row["source"], self.ecp[k]["source"])
            self.assertEqual(row["hx"], summary(archive))
            self.assertEqual(row["hx"]["blocks"], d//256)
            self.assertLess(row["hx"]["period_ps"], 40_000)
            self.assertEqual(row["layout"]["controls"], COUNT)
            self.assertEqual(row["layout"]["read_enable"], "1" if v == "forward_il" else "re")
            self.assertTrue(row["layout"]["active_low_mask"])
            self.assertEqual(set(row["layout"]["blocks"]), set(archive["paths"]["blocks"]))
            binary = gzip.decompress((HERE.parent/"stage39b"/"bits"/(k+".bin.gz")).read_bytes())
            self.assertEqual(row["hx"]["bitstream"], sha256(binary).hexdigest())

    def test_behavior(self):
        for depth in DEPTHS:
            inputs, expected, checks = vectors(depth)
            n = 66*depth+76
            self.assertEqual(len(checks.splitlines()), n)
            self.assertEqual(len(expected.splitlines()), 2*n)
            logs = set()
            for d, v, k in CASES:
                if d != depth:
                    continue
                run = self.data["cases"][k]["extra"]
                self.assertEqual(run["model"]["status"], "no_blackbox")
                self.assertIn("\\SB_RAM40_4K'", run["model"]["disabled"])
                self.assertTrue(run["model"]["disabled"].endswith("is a blackbox/whitebox module."))
                logs.add(run["interpreter"])
                self.assertEqual(run["original_masks"], self.ecp[k]["distributed_extra"])
                self.assertEqual(run["inputs"], hash_text(inputs))
                self.assertEqual(run["expected"], hash_text(expected))
                self.assertEqual((run["cycles"], run["observations"]), (n, 2*n-1))
                self.assertEqual(run["bits"], 16*d)
                self.assertEqual(run["bits"], self.data["cases"][k]["layout"]["bits"])
                self.assertEqual(run["raw_io"]["initial_unknown_bits"], 822)
                self.assertEqual(run["raw_io"]["first"], "1 S "+"0"*16+" "+"x"*16)
                self.assertNotEqual(run["raw_io"]["sha256"], run["expected"])
                self.assertEqual(run["trace"], dict.fromkeys(
                    [v.split("_")[-1], "mapped", "internal", "chip", "warm_io"], run["expected"]))
            self.assertEqual(len(logs), 1)

    def test_corruption(self):
        for d, _, k in CASES:
            case = self.data["cases"][k]
            for name, (step, good, bad) in predictions(d).items():
                self.assertEqual(case["faults"][name],
                                 dict(step=step, expected=good, observed=bad, delayed=step+1))
            self.assertNotEqual(case["faults"]["bitstream"], case["hx"]["bitstream"])
            self.assertIn("row=173 bit=11", case["layout"]["fault"]["error"])
        with self.assertRaises(ValueError):
            compare("1 S x 0\n", "1 S 0 0\n", "unknown bit")
        with self.assertRaises(ValueError):
            compare("1 S 0 0\n", "1 S 0 0\nEND 1\n", "truncated")
