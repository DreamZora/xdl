"""Call-site diagnostics, binding rules, shared definitions and CLI integration."""

import json
import subprocess
import sys
import unittest

from .project import Project
from .verify_rtl import ROOT


PAIR = "examples/hierarchy/Pair.xum"
LANE = "examples/hierarchy/Lane.xum"
COUNTER = "examples/counter/next.xum"


def pair_sources():
    return {s: (ROOT / s).read_text() for s in (PAIR, LANE, COUNTER)}


class InstanceTests(unittest.TestCase):
    def test_pair_cli(self):
        args = [sys.executable, "-m", "experiments.syntax", PAIR, "--lib", LANE, "--lib", COUNTER]

        def run(*extra):
            return subprocess.run([*args, *extra], cwd=ROOT, text=True,
                                  capture_output=True, timeout=10)

        sources = pair_sources()
        build = Project().build(sources, "Pair")
        self.assertEqual(run().stdout, build.rtl())
        doc = json.loads(run("--emit", "ir").stdout)
        self.assertEqual(doc["format"], "xumi-project-v1")
        definitions = doc["definitions"]
        self.assertEqual(len(definitions), 5)
        wide = definitions["Pair"]["instances"]["wide"]
        self.assertEqual(wide["controls"], {"clk": "clk", "rst": "rst"})
        self.assertEqual(wide["definition"], "Lane$W$16")
        leaf = definitions[wide["definition"]]["instances"]["counter"]
        self.assertEqual(leaf["definition"], "Counter$W$16")
        sig = json.loads(run("-P", "W=7", "--emit", "signature").stdout)
        self.assertEqual(sig["outputs"]["b"]["width"], 14)
        bad = run("-P", "W=33")
        self.assertEqual(bad.returncode, 1)
        self.assertEqual(bad.stdout, "")
        for fragment in ("Pair.wide", LANE, PAIR, "E_CONSTRAINT", "66 <= 64"):
            self.assertIn(fragment, bad.stderr)

    def test_bad_connections(self):
        for file, old, new, code in (
            (PAIR, "W = 2 * W", "W = 2 * W, W = W", "E_DUP"),
            (PAIR, "W = 2 * W", "X = 8", "E_PARAM"),
            (PAIR, "W = 2 * W", "W = en_b", "E_CONST"),
            (PAIR, "run = en_a", "data = en_a", "E_PORT"),
            (PAIR, "run = en_a", "run = en_a, run = en_b", "E_DUP"),
            (PAIR, ", run = en_a", "", "E_PORT"),
            (PAIR, "run = en_a", "run = 3", "E_RANGE"),
            (PAIR, "run = en_b", "run = narrow.data", "E_TYPE"),
            (PAIR, "wide.data", "wide.run", "E_NAME"),
            (PAIR, "wide.data", "narrow.data", "E_TYPE"),
            (PAIR, "clk = clk", "clk = en_b", "E_CLOCK"),
            (PAIR, "rst = rst", "rst = en_a", "E_RESET"),
            (LANE, "rising(clk)", "falling(clk)", "E_CLOCK"),
            (LANE, "high(rst)", "low(rst)", "E_RESET"),
        ):
            with self.subTest(old=old, new=new), self.assertRaisesRegex(ValueError, code):
                sources = pair_sources()
                self.assertIn(old, sources[file])
                sources[file] = sources[file].replace(old, new)
                Project().build(sources, "Pair")

    def test_crossing_via_instance(self):
        phases = (ROOT / "examples/clocks/phases.xum").read_text().replace(
            "next first = a", "inst u = Gate(x = a) next first = u.y")
        files = {"g": "module Gate(in x: bit, out y: bit) { drive y = !x }", "top": phases}
        Project().build(files, "TwoPhases")
        files["top"] = phases.replace("second = b", "second = !u.y")
        with self.assertRaisesRegex(ValueError, "E_CDC.*up.*down"):
            Project().build(files, "TwoPhases")

    def test_sharing_and_binding_edits(self):
        leaf = "module Block[W: pos = 8](in x: bit, out y: bit) { drive y = x }"
        top = """module T(in x: bit, out result: bit) {
            inst a = Block(x = x)
            inst b = Block[W = 8](x = !x)
            drive result = a.y & b.y
        }"""
        project = Project()
        first = project.build({"a": top, "b": leaf}, "T")
        self.assertCountEqual(first.definitions, ["Block$W$8", "T"])
        saved = first.rtl()
        second = project.build({"a": top.replace("W = 8", "W = 9"), "b": leaf}, "T")
        self.assertCountEqual(second.rebuilt, ["Block$W$9", "T"])
        self.assertEqual(second.reused, ("Block$W$8",))
        self.assertEqual(saved, first.rtl())
        self.assertNotEqual(saved, second.rtl())
        with self.assertRaisesRegex(ValueError, "E_MODULE"):
            project.build({"a": top, "b": leaf, "c": leaf}, "T")

    def test_output_reference_with_comment(self):
        files = pair_sources()
        files[PAIR] = files[PAIR].replace("wide.data", "wide // comment\n . data")
        graph = json.loads(Project().build(files, "Pair").ir())["definitions"]["Pair"]
        ref = graph["nodes"][graph["signals"]["b"]["drive"]]
        self.assertEqual(ref["signal"], "wide.data")
        at = ref["at"]
        line = files[PAIR].splitlines()[at["line"] - 1]
        self.assertEqual(line[at["column"] - 1:at["end_column"] - 1], "data")
