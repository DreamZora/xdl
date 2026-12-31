"""Manifest normalization, replay isolation and CLI diagnostics."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from .__main__ import snapshot, check_trace
from .fixtures import HERE, ROOT, pipeline
from ..hierarchy_probe import rig

COMPILER = Path(os.environ.get("XUMI_COMPILER", ROOT / "target/release/xumi")).resolve()
MANIFEST = '''version = 1
top = "UartTx"
source = "UartTx.xum"
libs = ["../Fifo2.xum"]
timing = ["clock.xumt"]
[params]
DIV = 3
[tests]
send = "short.jsonl"
'''


class Manifest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name) / "app"
        self.base.mkdir()
        self.path = self.base / "xumi.toml"
        self.path.write_text(MANIFEST)
        for target, source in [("UartTx.xum", "uart/UartTx.xum"), ("short.jsonl", "uart/short.jsonl"),
                               ("../Fifo2.xum", "fifo2/next.xum")]:
            (self.base / target).write_bytes((ROOT / "examples" / source).read_bytes())
        (self.base / "clock.xumt").write_text("timing for UartTx { clock clk = 10ns }")

    def inputs(self):
        with TemporaryDirectory() as tmp:
            work, inputs = snapshot(self.path, Path(tmp))
            self.assertEqual((work / "../Fifo2.xum").read_bytes(), (self.base / "../Fifo2.xum").read_bytes())
            self.assertFalse((work / "Other.xum").exists())
            return inputs

    def test_isolation_and_dependency_categories(self):
        initial = self.inputs()
        (self.base / "Other.xum").write_text("module Other")
        self.assertEqual(self.inputs(), initial)
        for path, role in [("short.jsonl", "tests"), ("clock.xumt", "timing"), ("../Fifo2.xum", "hardware")]:
            file = self.base / path
            original = file.read_bytes()
            file.write_bytes(original + b" ")
            current = self.inputs()
            changed = [k for k, v in current["digests"].items() if initial["digests"][k] != v]
            self.assertEqual(changed, [role])
            file.write_bytes(original)

    def test_malformed_or_ambiguous_inputs(self):
        for before, after in [("version = 1", "version = true"), ("DIV = 3", "DIV = false"),
                              ("libs =", "lib ="), ("[tests]", "[missing]"),
                              ('"../Fifo2.xum"', '"../Fifo2.xum", "./UartTx.xum"'),
                              ('"short.jsonl"', '"/short.jsonl"')]:
            with self.subTest(after=after), self.assertRaises(ValueError):
                self.path.write_text(MANIFEST.replace(before, after))
                self.inputs()
        self.path.write_text(MANIFEST)
        (self.base / "../Fifo2.xum").unlink()
        with self.assertRaises(FileNotFoundError):
            self.inputs()

    def test_trace_must_finish_and_match_exact_types(self):
        row = b'{"inputs":{"i":0},"expect":{"o":1}}'
        sample = b'{"sample":1,"before":null,"after":{"o":1}}\n'
        done = b'{"engine":"interpreter","status":"ok","samples":1,"checked":1}'
        self.assertEqual(check_trace("case", row, sample + done)["samples"], 1)
        for trace in [sample, done, sample + sample + done, sample.replace(b'"o":1', b'"o":true') + done,
                      sample + done.replace(b'"checked":1', b'"checked":true')]:
            with self.subTest(trace=trace), self.assertRaises(ValueError):
                check_trace("case", row, trace)

    def cli(self, manifest=None, failure=None):
        result = subprocess.run([sys.executable, "-m", "experiments.project_manifest",
                                 manifest or self.path, "--compiler", COMPILER],
                                cwd=ROOT, capture_output=True, text=True, timeout=20)
        if failure:
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn(failure, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def test_parameterized_project(self):
        result = self.cli()
        self.assertEqual(result["hierarchy"]["UartTx"]["params"], {"DIV": 3})
        self.assertEqual(result["traces"]["send"]["samples"], 33)
        self.assertEqual(result["clocks"][0]["period_ns"], "10")
        self.path.write_text(MANIFEST.replace("DIV = 3", "DIV = 4"))
        self.cli(failure="E_MISMATCH")
        self.path.write_text(MANIFEST)
        self.assertEqual(result, self.cli())

    def test_duplicate_module_and_wrong_top(self):
        (self.base / "duplicate.xum").write_bytes((self.base / "../Fifo2.xum").read_bytes())
        self.path.write_text(MANIFEST.replace('["../Fifo2.xum"]', '["../Fifo2.xum", "duplicate.xum"]'))
        self.cli(failure="E_MODULE")
        self.path.write_text(MANIFEST.replace('top = "UartTx"', 'top = "Fifo2"'))
        self.cli(failure="expected top Fifo2")

    def test_rig_relocated_reordered_and_unrelated_file(self):
        path = rig.FIXTURE / "xumi.toml"
        report = self.cli(path)
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["traces"]["first_frames"]["samples"], 96)
        self.assertEqual({k: v["instances"] for k, v in report["hierarchy"].items()}, rig.GRAPH)
        work, data = snapshot(path, self.base / "clone")
        copied = work / "xumi.toml"
        copied.write_text(
            'version = 1\ntop = "Rig"\nsource = "Rig.xum"\n'
            f'libs = {json.dumps(data["libs"][::-1])}\n'
            f'timing = {json.dumps(data["timing"][::-1])}\n'
            '[tests]\nfirst_frames = "../../project_manifest/rig.jsonl"\n'
        )
        (work / "junk.xum").write_text("invalid")
        self.assertEqual(self.cli(copied), report)

    def test_unresolved_instance_cannot_be_accepted_as_success(self):
        source = self.base / "UartTx.xum"
        source.write_text(source.read_text().replace("queue.ready_in", "missing.ready_in"))
        self.cli(failure="E_NAME")

    def test_pipe_replays_all_frozen_samples(self):
        work, data = snapshot(HERE / "pipe/xumi.toml", self.base / "clone")
        vectors = (work / data["tests"]["backpressure"]).read_text().splitlines()
        self.assertEqual(len(vectors), len(pipeline()))
        self.assertEqual(data["top"], "Pipe")
        report = self.cli(HERE / "pipe/xumi.toml")
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["traces"]["backpressure"]["samples"], 101)
        self.assertEqual(report["hierarchy"]["Pipe"]["instances"],
                         {"a": "Fifo2$W$8", "b": "Fifo2$W$8"})


if __name__ == "__main__":
    unittest.main()
