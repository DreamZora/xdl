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
        path = ROOT / "examples/blink/next.xum"
        d = compile_source(path.read_text())
        self.assertNotEqual(d.rtl(target="v"), d.rtl())
        for target in ("rtl", "sv", "v"):
            result = self.cli(path, "--emit", target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, d.rtl(target=target, source=path))
            if target != "v":
                self.assertEqual(result.stdout, d.rtl(source=path))

    def test_plain_rtl_is_explicit_and_only_available_for_rtl(self):
        path = ROOT / "examples/blink/next.xum"
        design = compile_source(path.read_text())
        for target in ("v", "sv"):
            run = self.cli(path, "--emit", target, "--no-source-comments")
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(run.stdout, design.rtl(target=target, comments=False))
            self.assertNotIn("// xumi:", run.stdout)
        result = self.cli(path, "--emit", "ir", "--no-source-comments")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--no-source-comments only applies to RTL", result.stderr)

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
        path = ROOT / "examples/clocks/both.xum"
        b = Project().build_files(path, [])
        for target in ("sv", "v"):
            self.assertIn("or negedge", b.rtl(simulation=True, target=target))
            with self.assertRaisesRegex(ValueError, "E_TARGET"):
                b.rtl(target=target)
        with self.assertRaisesRegex(ValueError, "E_TARGET"):
            b.rtl(target="invalid")
        with self.assertRaisesRegex(ValueError, "E_REQUEST"):
            request(Project(), path, [], '{"emit":"invalid"}')

    def test_switch_between_word_level_and_gate_netlists(self):
        top, *libs = [ROOT / src for src in (PAIR, LANE, COUNTER)]
        project = Project()
        for target in ("rtlil", "gates", "v", "rtlil", "sv"):
            result = request(project, top, libs, json.dumps({"emit": target}))
            cold = Project().build_files(top, libs).rtl(target=target)
            self.assertEqual(result[target], cold)
            if target in ("rtlil", "gates"):
                self.assertEqual(cold.count("module "), 5)
                self.assertEqual("cell $add " in cold, target == "rtlil")
                self.assertEqual("cell $_XOR_ " in cold, target == "gates")
                self.assertEqual(self.cli(top, "--lib", libs[0], "--lib", libs[1],
                                          "--emit", target).stdout, cold)

    def test_rejected_export_preserves_valid_output(self):
        path = ROOT / "examples/clocks/both.xum"
        b = Project().build_files(path, [])
        expected = b.rtl(simulation=True)
        for target in ("rtlil", "gates"):
            for simulation in (False, True):
                with self.assertRaisesRegex(ValueError, "E_TARGET"):
                    b.rtl(target=target, simulation=simulation)
            result = self.cli(path, "--emit", target, "--sim-rtl")
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("--sim-rtl only applies to RTL", result.stderr)
        self.assertEqual(b.rtl(simulation=True), expected)
