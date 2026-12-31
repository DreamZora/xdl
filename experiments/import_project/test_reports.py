"""An unchanged netlist cannot justify reuse of a report for stale source bytes."""

import json
import os
import unittest

from xumi_tools.project import build
from .test_project import COMPILER, REFERENCE, DesignCase


class Reports(DesignCase):
    def test_resources_stale_unused_member_and_raw_source(self):
        original = self.cli("resources", self.path)
        files = original["inputs"]["sources"]
        self.assertEqual(len(files), 7)
        self.assertIn("math/detail/Spare.xum", files)
        self.assertEqual(original["estimate"]["register_bits"], 13)
        raw = self.cli("resources", self.root / "PipeAdd.xum")
        self.assertEqual(set(raw["inputs"]["sources"]), {str(self.root / p) for p in files})
        self.assertEqual(raw["estimate"], original["estimate"])
        before = self.work / "resources.json"
        before.write_text(json.dumps(original))
        spare = self.root / "math/detail/Spare.xum"
        spare.write_text(spare.read_text() + "\n")
        self.cli("resources", self.path, failure="E_LOCK")
        build(self.path, COMPILER, write_lock=True)
        self.cli("resources", self.path, "--verify-report", before, failure="E_STALE_REPORT")
        comparison = self.cli("resources", self.path, "--compare", before)["comparison"]
        self.assertEqual(comparison["inputs"]["sources"], ["math/detail/Spare.xum"])
        self.assertTrue(comparison["inputs"]["project_changed"])
        self.assertFalse(comparison["outputs"])

    def test_timing_stale_index_in_raw_and_manifest_modes(self):
        args = ["--target", REFERENCE / "xumi.toml", "--export-only"]
        direct = [self.root / "PipeAdd.xum", "--timing", self.root / "clock.xumt",
                  "--timing", self.root / "ports.xumt", *args]
        project = [self.path, *args]
        for key, command in [("raw", direct), ("project", project)]:
            folder = self.work / key
            row = self.cli("timing", *command, "--out", folder)
            self.assertEqual(row["status"], "not_run")
            report = json.loads((folder / "report.json").read_bytes())
            self.assertEqual(len(report["sources"]), 7)
            self.assertEqual((folder / "design.sdc").read_text().count("_delay "), 26)
            self.assertTrue(self.cli("timing", *command, "--verify-report", folder / "report.json")["verified"])
        self.index.write_text(self.index.read_text() + "// comment only\n")
        report = self.work / "project/report.json"
        self.cli("timing", *project, "--verify-report", report, failure="E_LOCK")
        self.cli("timing", *direct, "--verify-report", self.work / "raw/report.json", failure="E_STALE_REPORT")
        build(self.path, COMPILER, write_lock=True)
        self.cli("timing", *project, "--verify-report", report, failure="E_STALE_REPORT")

    @unittest.skipUnless(os.getenv("XUMI_LIBERTY"), "set XUMI_LIBERTY for Yosys and three-corner OpenSTA")
    def test_four_synthesis_results_and_three_corners(self):
        report = self.cli("resources", self.path, "--synth", "all")
        self.assertEqual(set(report["generic"]), {"sv", "v", "rtlil", "gates"})
        self.assertEqual({v["mapped"]["flops"] for v in report["generic"].values()}, {13})
        args = [self.path, "--target", REFERENCE / "xumi.toml", "--liberty", os.environ["XUMI_LIBERTY"]]
        result = self.cli("timing", *args, "--out", self.work / "sta")
        self.assertEqual(result["status"], "met")
        self.assertEqual(len(result["views"]), 3)
        for row in result["views"].values():
            self.assertEqual((row["expected"], row["observed"]), (82, 82))
            self.assertEqual((row["min"]["violations"], row["max"]["violations"]), (0, 0))
        saved = self.work / "sta/report.json"
        self.assertTrue(self.cli("timing", *args, "--verify-report", saved)["verified"])
