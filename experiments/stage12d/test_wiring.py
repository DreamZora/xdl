"""Contract and checker regressions. Stage12d CLI separately runs source mutations."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.wiring import generate, layout, read_contract
from xumi_tools.wiring.check import exports, verify
from ..video import SOURCES
from .layouts import HERE, TOOL, run


COMPILER = Path(os.environ.get("XUMI", "target/release/xumi"))


class Contracts(unittest.TestCase):
    def test_masks_are_absolute(self):
        _, groups = read_contract(HERE / "video.json")
        self.assertEqual([f.mask for f in groups["Pixel"].values()], [255, 1792, 14336, 16384])
        self.assertEqual(groups["Patch"]["se"].mask, 255 << 64)
        self.assertEqual(groups["Pixel"]["last"].extract("word"), ["bit_at", 14, "word"])

    def test_bad_coverage_and_identifier(self):
        cases = {
            "overlap": [["a", 0, 2], ["b", 1, 1]],
            "gap": [["a", 0, 1], ["b", 2, 1]],
            "reverse": [["a", 1, 2], ["b", 0, 1]],
            "trailing": [["a", 0, 1]],
            "duplicate": [["a", 0, 1], ["a", 1, 2]],
            "zero": [["a", 0, 0], ["b", 0, 3]],
            "negative": [["a", -1, 4]],
            "overflow": [["a", 0, 4]],
            "illegal": [["a.b", 0, 3]],
            "boolean": [["a", False, 3]],
            "empty": [],
        }
        for name, rows in cases.items():
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "spec#/example"):
                layout(dict(width=3, fields=rows), "spec#/example")

    def test_duplicate_contract_keys_are_not_overwritten(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text('{"layouts": {}, "layouts": {}}')
            result = run([*TOOL, "layout", path, "Frame"], status=1)
            self.assertIn("duplicate key", result.stderr)
            self.assertEqual(result.stdout, "")


@unittest.skipUnless(COMPILER.is_file(), "build release or set XUMI to a compiler path")
class Project(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir, cls.mapping = exports(COMPILER, SOURCES[0], SOURCES[1:])

    def setUp(self):
        self.spec, self.layouts = read_contract(HERE / "video.json")

    def check(self):
        return verify(self.spec, self.layouts, self.ir, self.mapping)

    def test_trace_across_files(self):
        reply = self.check()
        self.assertEqual(len(reply["checked"]), 32)
        pin = reply["checked"]["VideoEdge.window.ready_out"]
        self.assertIn("Window.xdl:4:", pin["declaration"])
        self.assertIn("VideoEdge.xdl:9:", pin["expression"])
        self.assertIn("next.xdl:3:", pin["references"][0])
        self.assertEqual(reply["fields"]["Pixel.y"]["mask"], "0x3800")

    def test_omitted_pin(self):
        del self.spec["checks"]["VideoEdge.stage.valid_out"]
        with self.assertRaisesRegex(ValueError, "stage.valid_out: missing output contract"):
            self.check()

    def test_role_width_controls_and_sites(self):
        for endpoint, rule, marker in (
            ("stage.valid_in", ["output", 1], "expected output"),
            ("stage.data_out", ["output", 14], "expected width 14"),
            ("stage.clk", ["input", 1, "rst"], "expected control"),
            ("window.pixel", ["input", 8], "expression count"),
            ("window.pixel", ["input", 8, "ready_out"], "expected VideoEdge.ready_out"),
            ("x", ["drive", 3, ["field", "Pixel.typo", "stage.data_out"]], "bad field reference"),
        ):
            with self.subTest(name=endpoint), self.assertRaisesRegex(ValueError, marker):
                checks = self.spec["checks"] | {"VideoEdge." + endpoint: rule}
                verify(dict(self.spec, checks=checks), self.layouts, self.ir, self.mapping)

    def test_same_slice_on_wrong_container(self):
        self.layouts["Pixel"] = layout(dict(width=16, fields=[
            ["strength", 0, 8], ["x", 8, 3], ["y", 11, 3], ["last", 14, 1], ["reserved", 15, 1]
        ]), "test")
        with self.assertRaisesRegex(ValueError, "expected 16-bit field container, got 15"):
            self.check()

    def test_specialization_and_map(self):
        self.spec["instances"]["VideoEdge.stage"] = "Elastic$W$16"
        with self.assertRaisesRegex(ValueError, "expected Elastic"):
            self.check()
        self.spec["instances"]["VideoEdge.stage"] = "Elastic$W$15"
        self.mapping = deepcopy(self.mapping)
        pins = self.mapping["definitions"]["VideoEdge"]["instances"]["stage"]["pins"]
        pins["valid_in"]["references"] = ["ready_out"]
        with self.assertRaisesRegex(ValueError, "expected references"):
            self.check()

    def test_stale_expression_span(self):
        self.mapping = deepcopy(self.mapping)
        wire = self.mapping["definitions"]["VideoEdge"]["signals"]["tag"]
        wire["drivers"]["bind"]["source"]["line"] += 1
        with self.assertRaisesRegex(ValueError, "inconsistent expression position"):
            self.check()

    def test_single_bit_without_project(self):
        fields = layout(dict(width=1, fields=[["flag", 0, 1]]), "test")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "One.xum"
            path.write_text(generate("One", fields))
            rules = {"Layout_One.raw_word": ["input", 1], "Layout_One.value_flag": ["input", 1],
                     "Layout_One.packed_word": ["drive", 1, "value_flag"],
                     "Layout_One.mask_flag": ["drive", 1, ["mask", "One.flag"]],
                     "Layout_One.read_flag": ["drive", 1, ["field", "One.flag", "raw_word"]]}
            spec = dict(top="Layout_One", checks=rules, complete=["Layout_One"])
            reply = verify(spec, {"One": fields}, *exports(COMPILER, path))
            self.assertEqual(len(reply["checked"]), len(rules))

    def test_controlled_error_for_empty_contract(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text(json.dumps(dict(top="Adder", checks={})))
            reply = run([*TOOL, "check", path, "examples/adder/next.xum", "--compiler", COMPILER],
                        status=1)
            self.assertIn("nonempty checks", reply.stderr)
            self.assertNotIn("Traceback", reply.stderr)
