"""Check actual Icarus probe paths independently of the DUT's alarm outputs."""
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from xumi_tools.properties.probe import probe
from xumi_tools.verify.formal import interface, run
from xumi_tools.verify.trials import simulate


COMPILER = os.environ.get("XUMI_COMPILER", "target/release/xumi")
HERE = Path(__file__).parent / "probes"
PANEL = [COMPILER, HERE / "panel.xum", "--lib", HERE / "holder.xum"]
PATHS = ["panel.buf.always", "panel.peer.always", "panel.buf.large"]
STIMULUS = HERE / "stimulus.jsonl"


def replay(cmd, stimulus):
    top = interface(cmd)
    rows = [json.loads(line)["inputs"] for line in stimulus.read_text().splitlines()]
    return top, simulate(cmd, top, rows)


@unittest.skipUnless(shutil.which(COMPILER) and shutil.which("iverilog") and shutil.which("vvp"),
                     "needs the Xumi compiler and Icarus")
class ProbeTests(unittest.TestCase):
    def test_shared_definition_and_escaped_names(self):
        formats = ("v", "sv", "rtlil", "gates")
        original = [run([*PANEL, "--emit", fmt]) for fmt in formats]
        opts = [part for name in PATHS for part in ("--probe", name)]
        raw = subprocess.run([sys.executable, "-m", "xumi_tools", "properties", *PANEL[1:],
                              "--compiler", COMPILER, "--sim", STIMULUS, *opts],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(raw.returncode, 0, raw.stdout + raw.stderr)
        report = json.loads(raw.stdout)
        self.assertEqual(report["status"], "observed")
        result = report["probes"]
        self.assertEqual(result["engine"], "iverilog")
        signals = result["signals"]
        self.assertEqual(signals[PATHS[0]], signals[PATHS[1]])
        self.assertEqual(signals[PATHS[0]], dict(file=str(HERE / "holder.xum"), definition="holder",
                                                line=6, column=13, end_column=19, role="reg", width=4))
        self.assertEqual(signals[PATHS[2]]["role"], "let")

        previous = None
        expected = [(0, 0), (4, 0), (4, 5), (12, 5), (12, 5), (0, 0), (0, 10)]
        self.assertEqual(len(result["samples"]), len(expected))
        for i, (x, y) in enumerate(expected, 1):
            current = dict(zip(PATHS, (x, y, int(x >= 8))))
            self.assertEqual(result["samples"][i-1], dict(sample=i, before=previous, after=current))
            previous = current
        self.assertEqual([run([*PANEL, "--emit", fmt]) for fmt in formats], original)

    def test_generated_coordinates_and_invalid_paths(self):
        cmd = [COMPILER, "examples/std/position_log.xum", "--library-root", "stdlib"]
        top, frames = replay(cmd, Path("examples/std/position_log.jsonl"))
        pin = "position_log.readers.item[1]"
        result = probe(cmd, top, frames, [pin])
        self.assertEqual([row["after"][pin] for row in result["samples"][:5]], [0, 255, 255, 255, 4])
        for bad in ("readers.item[1]", "position_log.readers.item[2]", pin + ");"):
            with self.assertRaisesRegex(ValueError, "unknown probe|expected position_log"):
                probe(cmd, top, frames, [bad])
        with self.assertRaisesRegex(ValueError, "duplicate probe"):
            probe(cmd, top, frames, [pin, "position_log.readers.item$gen$1"])

    def test_divergence_is_not_reported_as_an_internal_observation(self):
        top, frames = replay(PANEL, STIMULUS)
        for phase in ("before", "after"):
            corrupted = frames.copy()
            corrupted[3] = replace(frames[3], **{phase: {"alarms": 3}})
            with self.assertRaisesRegex(RuntimeError, f"sample 4 {phase}"):
                probe(PANEL, top, corrupted, PATHS)
