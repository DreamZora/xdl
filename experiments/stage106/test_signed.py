"""Signed and mixed-version wiring contracts keep the bitcast visible."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.wiring.check import exports, verify


XDL = Path(os.environ.get("XDL", "target/release/xdl")).resolve()


@unittest.skipUnless(XDL.is_file(), "build xdl or set XDL")
class SignedWiring(unittest.TestCase):
    def test_typed_root_with_legacy_child(self):
        with TemporaryDirectory() as tmp:
            top, leaf = Path(tmp) / "route.xdl", Path(tmp) / "adder.xdl"
            leaf.write_text("module adder(in d:uint[4],out q:uint[4]) { drive q=d +% 1 }")
            top.write_text("""module route(in x:sint[4],out y:sint[4]) {
                inst inc=adder(d=as_uint(x))
                drive y=as_sint(inc.q)
            }""")
            ir, mapping = exports(XDL, top, [leaf])
            self.assertEqual(ir["format"], "xdl-project-v2")
            self.assertEqual(ir["definitions"]["adder"]["format"], "xdl-ir-v1")
            self.assertEqual(ir["definitions"]["route"]["format"], "xdl-ir-v2")
            rules = {"route.inc.d": ["input", 4, ["slice", 3, 0, "x"]],
                     "route.y": ["drive", 4, ["slice", 3, 0, "inc.q"]]}
            spec = dict(top="route", checks=rules)
            self.assertEqual(verify(spec, {}, ir, mapping)["checked"].keys(), rules.keys())
            rules["route.y"] = ["drive", 4, "inc.q"]
            with self.assertRaisesRegex(ValueError, "expected .*inc.q.*got .*slice"):
                verify(spec, {}, ir, mapping)

    def test_typed_module(self):
        with TemporaryDirectory() as tmp:
            top = Path(tmp) / "direct.xdl"
            top.write_text("module direct(in x:sint[1],out y:sint[1]) { drive y=x }")
            ir, mapping = exports(XDL, top)
            self.assertEqual(ir["format"], "xdl-ir-v2")
            spec = dict(top="direct", checks={"direct.y": ["drive", 1, "x"]})
            self.assertIn("direct.y", verify(spec, {}, ir, mapping)["checked"])

    def test_equal_width_conversion_needs_an_explicit_field_rule(self):
        with TemporaryDirectory() as tmp:
            top = Path(tmp) / "bridge.xdl"
            top.write_text("""module bridge(sink a:A, source b:B) {
                interface A { out level:sint[4] }
                interface B { out level:uint[4] }
                drive b.level = as_uint(a.level)
            }""")
            ir, mapping = exports(XDL, top)
            spec = dict(top="bridge", links={"bridge": [["a", "b"]]})
            with self.assertRaisesRegex(ValueError, r"incompatible direction or type.*sint\[4\].*uint\[4\]"):
                verify(spec, {}, ir, mapping)
            explicit = {"bridge.b.level": ["drive", 4, ["slice", 3, 0, "a.level"]]}
            checked = verify(dict(top="bridge", checks=explicit), {}, ir, mapping)["checked"]
            self.assertIn("bridge.a.level", checked["bridge.b.level"]["references"][0])
