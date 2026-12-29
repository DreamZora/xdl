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
