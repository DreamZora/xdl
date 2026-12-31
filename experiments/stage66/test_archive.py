from unittest import TestCase

from xumi_tools.project.manifest import digest
from ..evidence import read_json, snapshot
from ..ram_evidence import RAM_1_1_0, RAM_1_1_1, approved_package
from ..stage66route import PACKAGE, SEEDS
from . import ARCHIVE, read


class CurrentPackage(TestCase):
    def test_installed_files(self):
        files = approved_package()["files"]
        self.assertEqual(files, {name: digest(PACKAGE/name) for name in files})


class Archive(TestCase):
    def test_package(self):
        current = read(ARCHIVE)
        self.assertEqual(current["package"], approved_package()["files"])
        for revision in (RAM_1_1_0, RAM_1_1_1):
            with self.subTest(revision=revision), snapshot(revision, PACKAGE) as root:
                record = read_json(revision, "experiments/stage66/results.json")
                files = record["package"]
                self.assertEqual(len(files), 7)
                self.assertEqual(files, {name: digest(root/PACKAGE/name) for name in files})
                self.assertEqual(record["cases"], current["cases"])
                self.assertEqual(record["rejected"], current["rejected"])

    def test_coverage(self):
        data = read(ARCHIVE)["cases"]
        references = read_json(RAM_1_1_1, "experiments/stage66paths/results.json")
        physical = read_json(RAM_1_1_1, "experiments/stage66route/results.json")
        self.assertEqual(len(data), 4)
        for seed in SEEDS:
            name = f"seed{seed}"
            row = data[name]
            self.assertEqual(row["status"], "incomplete")
            self.assertEqual(row["negative_estimates"], 0)
            self.assertEqual(row["checked"], dict(arrivals=248, endpoints=226, critical=8))
            self.assertEqual(row["paths_sha256"], references[str(seed)]["paths_sha256"])
            self.assertEqual(row["summary"], references[str(seed)]["summary"])
            self.assertEqual(row["bitstream"], physical["seeds"][name]["files"]["design.asc"])
            self.assertEqual(row["sdf"], physical["seeds"][name]["files"]["design.sdf"])
            for field in ("hold", "pad_delay", "skew"):
                self.assertEqual(row["summary"][field], "unverified")

    def test_rejections(self):
        data = read(ARCHIVE)
        bad = data["cases"]["violated"]
        self.assertEqual(bad["status"], "violated")
        self.assertEqual(bad["negative_estimates"], 33)
        self.assertEqual(bad["summary"]["per_clock"]["tx_clk"]["min_slack_ps"], "-3414")
        self.assertEqual(set(data["rejected"]), {"domain", "missing", "fraction", "missing_pin",
                         "duplicate_pin", "other_model", "seed", "design.sdf", "coverage.json",
                         "paths.json", "stale_constraint"})
