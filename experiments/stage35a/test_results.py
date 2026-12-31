"""Offline consistency checks for every one-cycle implementation."""
from decimal import Decimal
from hashlib import sha256
from itertools import product
import unittest

from xumi_tools.project import digest
from xumi_tools.timing import LIBRARIES
from ..stage30c import FORMATS, WIDTHS, pairs, vectors
from . import DESIGNS, DRIVE, HERE, PROFILES, script, segmented, source
from .__main__ import BASE, SCAN, check_base, load


class Results(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = load(HERE/"report.json")
        cls.rows = cls.report["rows"]

    def test_matrix(self):
        self.assertEqual(self.report["inputs"], {f.name: digest(f) for f in (BASE, SCAN, HERE/"check.v")})
        keys = ["name", "width", "fmt", "profile"]
        self.assertEqual([tuple(row[k] for k in keys) for row in self.rows],
                         list(product(DESIGNS, WIDTHS, FORMATS, PROFILES)))
        for width, lanes in [(1, 4), (32, 1), (32, 3.5)]:
            with self.assertRaises(ValueError):
                segmented(width, lanes)

    def test_recipes_and_control(self):
        baseline = load(BASE)["rows"]
        for row in self.rows:
            hashes = row["sha256"].copy()
            hashes.pop("cells.v")
            profile, w = row["profile"], row["width"]
            with self.subTest(design=row["name"], width=w, fmt=row["fmt"], profile=profile):
                self.assertEqual(hashes["XFirstOne.xum"], sha256(source(row["name"], w).encode()).hexdigest())
                self.assertEqual(hashes["map.ys"], sha256(script(profile).encode()).hexdigest())
                self.assertEqual(hashes.get("abc.constr"),
                                 sha256(DRIVE.encode()).hexdigest() if profile != "base" else None)
                prior = next(r for r in baseline if r["width"] == w and r["name"] == "tree")
                for k in ("design.sdc", "Probe.xum", "probe.xumt", "vectors.txt"):
                    self.assertEqual(hashes[k], prior["sha256"][k])
                if row["name"] == "tree" and profile == "base":
                    check_base(dict(row, sha256=hashes), baseline)

    def test_behavior_and_proof_controls(self):
        for row in self.rows:
            w = row["width"]
            self.assertEqual(row["vectors"], len(list(vectors(w))))
            self.assertEqual((row["sat"], row["missing_msb"]), ("proved", "witness"))
            for kind in ("generic", "mapped"):
                self.assertEqual(row[kind]["flops"], 2*w+2)
            if w == 32 and row["fmt"] == "gates":
                self.assertEqual(row["cut"]["missing"], 2)
                self.assertTrue(row["cut"]["diagnostic"].startswith("E_COVERAGE:"))
            else:
                self.assertIsNone(row["cut"])
        self.assertEqual(sum(r["vectors"] for r in self.rows), 50490)

    def test_corners(self):
        total = 0
        for row in self.rows:
            self.assertEqual(row["model"], LIBRARIES)
            self.assertEqual(set(row["views"]), set(LIBRARIES))
            for corner, view in row["views"].items():
                self.assertEqual(view["observed"], 2*len(list(pairs(row["width"]))))
                total += view["observed"]
                for key, sign in (("min", 1), ("max", -1)):
                    path = view[key]
                    slack = sign*(path["arrival_fs"]-path["required_fs"])
                    # OpenSTA rounds arrival, required and slack independently to fs.
                    self.assertLessEqual(abs(slack - Decimal(path["slack_ns"])*10**6), 1)
                    self.assertEqual(slack < 0, path["violations"] > 0)
                self.assertGreaterEqual(Decimal(view["min"]["slack_ns"]), 0)
                if corner.startswith("slow"):
                    self.assertGreater(view["max"]["violations"], 0)
        self.assertEqual(total, 331020)
