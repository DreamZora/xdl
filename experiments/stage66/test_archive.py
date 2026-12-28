from unittest import TestCase

from xdl_tools.project.manifest import digest
from ..stage66route import PACKAGE, SEEDS
from . import ARCHIVE, HERE, read


class Archive(TestCase):
    def test_package(self):
        files = read(ARCHIVE)["package"]
        self.assertEqual(len(files), 7)
        self.assertEqual(files, {name: digest(PACKAGE/name) for name in files})

    def test_coverage(self):
        data = read(ARCHIVE)["cases"]
        references = read(HERE.parent/"stage66paths/results.json")
        physical = read(HERE.parent/"stage66route/results.json")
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
