"""Both report tools must agree on the actual selected logical keys."""

import json
import os
import unittest

from xumi_tools.project import build, resolve
from .test_project import COMPILER, REFERENCE, WorkspaceCase


class Reports(WorkspaceCase):
    def raw_args(self):
        project = resolve(self.path)
        cmd = [project.source]
        for file in project.libs:
            cmd.extend(["--lib", file])
        for key, path in project.libraries.items():
            cmd.extend(["--library", f"{key}={path}"])
        for file in project.timing:
            cmd.extend(["--timing", file])
        return cmd

    def test_sources_and_old_report(self):
        initial = self.cli("resources", self.path)
        explicit = self.cli("resources", *self.raw_args())
        inputs = initial["inputs"]
        self.assertEqual(len(inputs["sources"]), 11)
        self.assertEqual(len(inputs["bindings"]), 4)
        self.assertEqual(initial["estimate"], explicit["estimate"])
        self.assertEqual(inputs["libraries"]["basic.ops"], "normal/ops.xum")
        self.assertEqual(explicit["inputs"]["libraries"]["basic.ops"], str(self.root / "normal/ops.xum"))
        old = self.work / "resources.json"
        old.write_text(json.dumps(initial))
        self.switch()
        self.cli("resources", self.path, failure="E_LOCK")
        build(self.path, COMPILER, write_lock=True)
        self.cli("resources", self.path, "--verify-report", old, failure="E_STALE_REPORT")
        compared = self.cli("resources", self.path, "--compare", old)
        self.assertEqual(compared["comparison"]["inputs"]["libraries"], ["basic.ops"])
        self.assertTrue(compared["comparison"]["inputs"]["project_changed"])
        self.assertEqual(compared["inputs"]["libraries"]["basic.ops"], "alternate/ops.xum")

    def test_export_and_override_rejection(self):
        args = ["--target", REFERENCE / "xumi.toml", "--export-only"]
        raw = self.raw_args()
        self.cli("timing", *raw, *args, "--out", self.work / "raw")
        self.cli("timing", self.path, *args, "--out", self.work / "prior")
        prior = self.work / "prior/report.json"
        report = json.loads(prior.read_bytes())
        self.assertEqual(report["status"], "not_run")
        self.assertEqual(len(report["bindings"]), 4)
        self.assertEqual((self.work / "raw/design.sdc").read_bytes(),
                         (self.work / "prior/design.sdc").read_bytes())
        for tool, extra in (("timing", [*args, "--out", self.work / "override"]), ("resources", [])):
            self.cli(tool, self.path, *extra, "--library", "common.pack=other.xum", failure="E_INPUT")
            self.cli(tool, *raw, *extra, "--library", "common.pack=other.xum", failure="E_LIBRARY")
        self.switch()
        self.cli("timing", self.path, *args, "--verify-report", prior, failure="E_LOCK")
        build(self.path, COMPILER, write_lock=True)
        self.cli("timing", self.path, *args, "--verify-report", prior, failure="E_STALE_REPORT")

    @unittest.skipUnless(os.getenv("XUMI_LIBERTY"), "set XUMI_LIBERTY for Yosys and OpenSTA")
    def test_synthesis_and_timing(self):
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
        self.assertTrue(self.cli("timing", *args, "--verify-report", self.work / "sta/report.json")["verified"])
