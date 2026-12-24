"""Output selection across the CLI, in-memory builds and persistent sessions."""

import json
import subprocess
import sys
import unittest

from .frontend import compile_source
from .project import Project
from .session import request
from .test_instances import PAIR, LANE, COUNTER
from .verify_rtl import ROOT


class OutputTests(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, "-m", "experiments.syntax", *args],
                              cwd=ROOT, capture_output=True, text=True, timeout=10)

    def test_default_and_explicit_dialects(self):
        path = ROOT / "examples/blink/next.xdl"
        d = compile_source(path.read_text())
        self.assertNotEqual(d.rtl(target="v"), d.rtl())
        for target in ("rtl", "sv", "v"):
            result = self.cli(path, "--emit", target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, d.rtl(target=target))
            if target != "v":
                self.assertEqual(result.stdout, d.rtl())

    def test_session_caches_by_format(self):
        top, *libs = [ROOT / src for src in (PAIR, LANE, COUNTER)]
        project = Project()
        old = None
        for target in ("sv", "v", "sv", "rtl"):
            result = request(project, top, libs, json.dumps({"emit": target}))
            cold = Project().build_files(top, libs).rtl(target=target)
            self.assertEqual(result[target], cold)
            if old is None:
                old = cold
                self.assertEqual(len(result["rebuilt"]), 5)
            else:
                self.assertEqual(len(result["reused"]), 5)
                self.assertEqual(result["rebuilt"], ())
                self.assertEqual(cold == old, target != "v")
            cmd = self.cli(top, "--lib", libs[0], "--lib", libs[1], "--emit", target)
            self.assertEqual(cmd.returncode, 0, cmd.stderr)
            self.assertEqual(cold, cmd.stdout)

    def test_simulation_flag_and_unsupported_output(self):
        path = ROOT / "examples/clocks/both.xdl"
        b = Project().build_files(path, [])
        for target in ("sv", "v"):
            self.assertIn("or negedge", b.rtl(simulation=True, target=target))
            with self.assertRaisesRegex(ValueError, "E_TARGET"):
                b.rtl(target=target)
        with self.assertRaisesRegex(ValueError, "E_TARGET"):
            b.rtl(target="invalid")
        with self.assertRaisesRegex(ValueError, "E_REQUEST"):
            request(Project(), path, [], '{"emit":"invalid"}')
