"""Independent checks on mapping, resource reporting, and measurement provenance."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from experiments.legacy_release import ROOT as V1
from xdl_tools.resources.difference import compare
from xdl_tools.timing import TYPICAL, mapping

ROOT = Path(__file__).resolve().parents[2]
COMPILER = Path(os.environ.get("XDL_COMPILER", ROOT / "target/release/xdl")).resolve()
LIBERTY = os.environ.get("XDL_LIBERTY")
PROBE = ROOT / "experiments/stage30c"
PICK = V1 / "stdlib/std/XFirstOne.xdl"


class Isolation(unittest.TestCase):
    def test_mapping_has_no_intermediate_export(self):
        script = mapping.script("Probe")
        self.assertTrue(script.startswith(mapping.read_design("Probe") + "synth "))
        self.assertNotIn("raw.json", script)

    @unittest.skipUnless(COMPILER.is_file(), "build xdl or set XDL_COMPILER")
    def test_resource_commands_and_incompatible_reports(self):
        result = json.loads(subprocess.check_output(
            [sys.executable, "-m", "xdl_tools", "resources", "examples/storage/rom.xdl",
             "--image", "CODE=examples/storage/rom.hex", "--synth", "all", "--compiler", COMPILER],
            cwd=ROOT, timeout=90))
        self.assertEqual(set(result["generic"]), {"sv", "v", "rtlil", "gates"})
        for target, group in result["generic"].items():
            self.assertIn("write_json raw.json", group["inspect_command"])
            self.assertNotIn("synth -", group["inspect_command"])
            self.assertNotIn("raw.json", group["command"])
            self.assertIn("write_json mapped.json", group["command"])
            legacy = deepcopy(result)
            del legacy["generic"][target]["inspect_command"]
            with self.assertRaisesRegex(ValueError, "different synthesis commands"):
                compare(legacy, result)

    @unittest.skipUnless(LIBERTY and COMPILER.is_file(), "set XDL_LIBERTY and build xdl")
    def test_public_timing_matches_isolated_65bit_netlist(self):
        evidence = json.loads((PROBE / "report.json").read_bytes())
        expected = next(row for row in evidence["rows"] if row["name"] == "original"
                        and row["width"] == 65 and row["fmt"] == "rtlil")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            args = [sys.executable, "-m", "xdl_tools", "timing", PROBE / "Probe.xdl",
                    "--compiler", COMPILER, "--lib", PICK, "--timing", PROBE / "probe.xdlt",
                    "-P", "W=65", "--target", ROOT / "examples/stage10/xdl.toml",
                    "--liberty", LIBERTY, "--corner", TYPICAL]

            def invoke(*extra):
                return subprocess.run([*args, *extra], capture_output=True, cwd=ROOT, timeout=120)

            result = invoke("--out", work)
            self.assertEqual(result.returncode, 1, result.stderr)
            report = json.loads((work/"report.json").read_bytes())
            self.assertEqual(report["status"], "violated")
            self.assertIn("raw.ys", report["artifacts"])
            self.assertEqual(report["artifacts"]["mapped.v"], expected["sha256"]["mapped.v"])
            actual, reference = report["views"][TYPICAL], expected["views"][TYPICAL]
            self.assertEqual(actual["observed"], reference["observed"])
            for mode in ("min", "max"):
                self.assertEqual(actual[mode]["violations"], reference[mode]["violations"])
                for key in ("arrival_fs", "required_fs", "slack_ns"):
                    self.assertEqual(actual[mode]["worst"][key], reference[mode][key])
            (work/"raw.ys").write_text("# changed inspection\n")
            stale = invoke("--verify-report", work/"report.json")
            self.assertEqual(stale.returncode, 2, stale.stderr)
            self.assertEqual(json.loads(stale.stderr)["code"], "E_STALE_REPORT")
