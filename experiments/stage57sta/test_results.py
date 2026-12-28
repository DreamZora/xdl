"""Check the archived installation and all observations without running external tools."""
from decimal import Decimal
import json
import tomllib
import unittest

from experiments.sta_probe.ihp.check import CASES
from .reference import (ADD, BASE, BRIDGE, CORNERS, HERE, NAME, PKG, SLOW, STATUS,
                        corners, digest, fingerprint, reference)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = json.loads((HERE/"results.json").read_bytes())

    def test_deployment(self):
        self.assertEqual(self.result["baseline"], BASE)
        self.assertEqual(self.result["empty_replay"], {"control": 246, "divide": 12})
        self.assertEqual(self.result["models"], {corner: sha for corner, sha, *_ in CASES})
        self.assertEqual(self.result["tools"]["sta"]["version"], "2.0.17")
        manifest = tomllib.loads((PKG/"package.toml").read_text())
        names = ["package.toml", *manifest["files"].values()]
        expected = dict(files={path: digest(PKG/path) for path in names}, version=manifest["version"],
                        path="external package", dependencies=[])
        self.assertEqual(self.result["lock"], {"format": "xdl-extensions-v1", "roots": {NAME: NAME},
                                               "packages": {NAME: expected}})

    def test_observations(self):
        cases = self.result["cases"]
        self.assertEqual({name: row["status"] for name, row in cases.items()}, STATUS)
        for group in (ADD, BRIDGE):
            self.assertEqual(len({cases[name]["mapped"] for name in group}), 1)
            self.assertEqual(len({cases[name]["constraints"] for name in group}), len(group))
        for name, result in cases.items():
            self.assertEqual(set(result["views"]), set(corners(name)))
            for corner, view in result["views"].items():
                with self.subTest(case=name, corner=corner):
                    points = reference(name, corner)
                    self.assertEqual(len(points), 82 if name in ADD else 4)
                    scale = 10**6 if name in ADD else 1
                    times = [Decimal(row[-1])/scale for row in points if row[-1] != "-"]
                    self.assertEqual(view["points_sha256"], fingerprint(points))
                    self.assertEqual(view["expected"], len(points))
                    self.assertEqual(view["observed"], len(times))
                    self.assertEqual(view["waived"], 2 if name == "level-async" else 0)
                    self.assertEqual(Decimal(view["worst_ns"]), min(times))
                    self.assertEqual(view["violations"], sum(t < 0 for t in times))

    def test_old_rejection(self):
        row = self.result["old_error"]
        self.assertEqual((row["code"], row["corner"], row["delta_fs"]), ("E_SLACK", SLOW, 3))
        self.assertEqual(set(row["logs_without_tokens"]), set(CORNERS))
        self.assertEqual(row["slack_ns"], reference("divide", SLOW)[-1][-1])
        delta = Decimal(row["slack_ns"]) - (Decimal(row["required_ns"])-Decimal(row["arrival_ns"]))
        self.assertEqual(delta*10**6, row["delta_fs"])

    def test_missing_evidence(self):
        self.assertEqual(self.result["errors"], dict(
            changed_model="E_MODEL", missing_corner="E_MODEL", wrong_corner="E_CORNER",
            stale_constraint="E_STALE_REPORT", truncated_clock_log="E_STALE",
            changed_native="E_LOCK", changed_package="changed extension lock",
            path_cut={"exit": 0, "missing": 2}))
