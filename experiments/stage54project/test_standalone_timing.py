"""Exercise both timing commands in a deployment without the experiment tree."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[2]
XUMI = Path(os.getenv("XUMI_COMPILER", "target/release/xumi")).resolve()
LIBERTY = os.getenv("XUMI_LIBERTY")


class StandaloneTiming(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="xumi standalone ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        shutil.copytree(ROOT/"xumi_tools", self.work/"xumi_tools",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT/"examples/stage10", self.work/"design")

    def invoke(self, tool, *args):
        # Ignore PYTHONPATH and site packages, including editable installs.
        proc = subprocess.run([sys.executable, "-E", "-S", "-m", "xumi_tools", tool,
                               "--compiler", XUMI, *args], cwd=self.work,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return json.loads(proc.stdout)

    def test_explicit_and_manifest_targets_emit_the_same_sdc(self):
        manifest = "design/xumi.toml"
        one = self.invoke("timing", manifest, "--export-only", "--out", "manifest")
        two = self.invoke("timing", "design/PipeAdd.xum", "--target", manifest,
                          "--timing", "design/p10.xumt", "--timing", "design/ports.xumt",
                          "--export-only", "--out", "explicit")
        for report in (one, two):
            self.assertEqual((report["status"], report["views"]), ("not_run", {}))
        sdc = (self.work/"manifest/design.sdc").read_bytes()
        self.assertEqual(sdc.count(b"_delay "), 26)
        self.assertEqual(sdc, (self.work/"explicit/design.sdc").read_bytes())

    @unittest.skipUnless(LIBERTY, "set XUMI_LIBERTY for mapped OpenSTA runs")
    def test_real_single_and_generated_clocks(self):
        models = Path(LIBERTY).resolve()
        one = self.invoke("timing", "design/xumi.toml", "--liberty", models, "--out", "one")
        self.assertEqual((one["status"], len(one["views"])), ("met", 3))
        for view in one["views"].values():
            self.assertEqual((view["expected"], view["observed"]), (82, 82))

        shutil.copyfile(ROOT/"examples/clocks/level.xum", self.work/"level.xum")
        for name in ("generated.toml", "generated.xumt"):
            shutil.copyfile(ROOT/"experiments/stage24"/name, self.work/name)
        two = self.invoke("clockpaths", "level.xum", "--timing", "generated.xumt",
                          "--relation", "generated.toml", "--liberty", models, "--out", "two")
        self.assertEqual((two["status"], two["full_design"]), ("checked", "not_run"))
        self.assertEqual(two["views"]["typ_1p20V_25C"],
                         dict(expected=4, observed=4, waived=0, violations=0))
