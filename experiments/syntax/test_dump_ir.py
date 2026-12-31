import json
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from pathlib import Path

from .dump_ir import dump
from .frontend import compile_source
from ..example_history import ROOT as ORIGINAL
from .suite import VARIANTS, cases
from .verify_rtl import ROOT


def cli(*args):
    return subprocess.run([sys.executable, "-m", "experiments.syntax", *args],
                          cwd=ROOT, text=True, capture_output=True, timeout=10)


class DumpTests(unittest.TestCase):
    def test_corpus_links_and_repeatability(self):
        examples = ORIGINAL / "examples"
        tasks = [(examples / name / f"{variant}.xdl", params)
                 for name, params, _ in cases() for variant in VARIANTS]
        tasks.extend((p, {}) for p in (examples / "clocks").glob("*.xdl"))
        for path, params in tasks:
            with self.subTest(file=path.name, circuit=path.parent.name, params=params):
                text = path.read_text()
                graph = dump(compile_source(text, params), path)
                self.assertEqual(graph, dump(compile_source(text, params), path))
                data = json.loads(graph)
                for i, node in enumerate(data["nodes"]):
                    self.assertEqual(node["id"], i)
                    self.assertTrue(all(0 <= j < i for j in node["args"]))
                    if node["op"] == "ref":
                        signal = data["signals"][node["signal"]]
                        self.assertEqual(signal["type"], node["type"])
                for signal in data["signals"].values():
                    for field in ("drive", "follow", "bind", "reset_value", "next"):
                        if field in signal:
                            root = data["nodes"][signal[field]]
                            self.assertEqual(root["type"], signal["type"])

    def test_cli(self):
        src = "examples/adder/next.xum"
        result = cli(src, "--emit", "ir", "-P", "W=65")
        self.assertEqual(result.returncode, 0, result.stderr)
        ir = json.loads(result.stdout)
        self.assertEqual(ir["source"], src)
        self.assertEqual(ir["parameters"], {"W": 65})
        self.assertEqual(ir["format"], "xumi-ir-v1")
        wide = ir["nodes"][ir["signals"]["wide"]["bind"]]
        self.assertEqual((wide["op"], wide["type"], wide["width"]), ("+&", "uint[66]", 66))
        self.assertEqual([ir["nodes"][i]["signal"] for i in wide["args"]], ["a", "b"])
        at = wide["at"]
        line = (ROOT / src).read_text().splitlines()[at["line"] - 1]
        self.assertEqual(line[at["column"] - 1:at["end_column"] - 1], "+&")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "adder.json"
            saved = cli(src, "--emit", "ir", "-P", "W=65", "-o", path)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            self.assertEqual(saved.stdout, "")
            self.assertEqual(path.read_text(), result.stdout)

    def test_domains_and_storage(self):
        def load(name):
            src = ROOT / "examples/clocks" / f"{name}.xum"
            return json.loads(dump(compile_source(src.read_text()), src))

        ir = load("level")
        self.assertEqual(ir["domains"]["dst"]["reset"],
                         {"mode": "async_sync", "active_high": False,
                          "signal": "rst_dst_n", "release_stages": 2})
        self.assertEqual(ir["sync_level"]["sampled"]["stages"], ["xumi$sampled$meta", "sampled"])
        self.assertEqual(ir["signals"]["sampled"]["domain"], "dst")
        self.assertEqual(ir["signals"]["held"]["domain"], "src")
        self.assertEqual(ir["nodes"][ir["signals"]["held"]["next"]]["signal"], "data_in")
        self.assertNotIn("reset_value", load("phases")["signals"]["first"])
        latched = load("low")
        self.assertFalse(latched["latch"]["high"])
        self.assertIn("follow", latched["signals"]["q"])
        self.assertNotIn("drive", latched["signals"]["q"])

    def test_ir_is_independent_of_rtl_target(self):
        src = "examples/clocks/both.xum"
        ir = cli(src, "--emit", "ir")
        self.assertEqual(ir.returncode, 0, ir.stderr)
        self.assertEqual(json.loads(ir.stdout)["domains"]["default"]["edge"], "both")
        rtl = cli(src)
        self.assertEqual(rtl.returncode, 1)
        self.assertIn("E_TARGET", rtl.stderr)
        self.assertEqual(rtl.stdout, "")
        self.assertEqual(cli(src, "--emit", "ir", "--sim-rtl").returncode, 2)
