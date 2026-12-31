import json
import os
import shutil
import subprocess
import sys
import unittest

from .__main__ import HERE


COMPILER = os.environ.get("XUMI_COMPILER", "target/release/xumi")


@unittest.skipUnless(shutil.which(COMPILER), "need Xumi")
class CommandTests(unittest.TestCase):
    def invoke(self, code, *args):
        command = [sys.executable, "-m", "xumi_tools", "properties", HERE / "guard.xum",
                   "--compiler", COMPILER, "--trigger", "trip", "--response", "closed",
                   "--within", "2", *args]
        run = subprocess.run(command, capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        return json.loads(run.stdout)

    def test_trace(self):
        args = ["--sim", HERE / "guard.jsonl"]
        self.assertEqual(self.invoke(0, *args, "--enable", "run")["status"], "sampled")
        failure = self.invoke(1, *args)
        self.assertEqual(failure["status"], "counterexample")
        self.assertEqual(failure["first"]["sample"], 4)
        self.assertEqual(failure["trace"]["rows"][0]["driver"]["line"], 8)
        for key in ("clk", "rst", "missing"):
            self.assertEqual(self.invoke(2, *args, "--enable", key)["status"], "error")

    @unittest.skipUnless(shutil.which("yosys"), "need Yosys")
    def test_bound(self):
        args = ["--formal", "sv", "--enable", "run"]
        self.assertEqual(self.invoke(3, *args, "--depth", "2")["status"], "unobserved")
        self.assertEqual(self.invoke(0, *args)["status"], "proved")
