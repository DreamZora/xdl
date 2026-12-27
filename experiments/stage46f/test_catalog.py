"""Exercise two same-named libraries, a private helper and a transitive logical edge."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.catalog import bindings, select
from xdl_tools.project import ProjectError

XDL = Path("target/release/xdl")


class Catalog(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)/'chips "芯片"'
        self.root.mkdir()
        self.map = self.root/"keys.toml"
        self.map.write_text('''[libraries]
"std.bits" = "top file.xdl"
"other.bits" = "other.xdl"
"unused.key" = "unavailable.xdl"
''')
        self.top = self.root/"top file.xdl"
        self.top.write_text('''library Blocks {
            // export Fake from "not-used.xdl"
            export Cell from "caller.xdl"
            private Helper from "helper.xdl"
        }''')
        self.impl = self.root/"caller.xdl"
        self.impl.write_text('''import other.bits as B
        module Cell[W:pos=4](in d:uint[W],out q:uint[W]) where W<=8 {
          inst inner=Helper[W=W](d=d)
          inst peer=B.Cell[W=W](d=inner.q)
          drive q=peer.q
        }''')
        self.helper = self.root/"helper.xdl"
        self.helper.write_text("module Helper[W:pos=4](in d:uint[W],out q:uint[W]) {drive q=d}")
        (self.root/"other.xdl").write_text('library Blocks { export Cell from "other-cell.xdl" }')
        (self.root/"other-cell.xdl").write_text(
            "module Cell[W:pos=7](in d:uint[W],out q:uint[W]) {drive q=d +% 1}")

    def selected(self, *keys):
        return select(XDL, bindings([self.map], []), keys)

    def test_binding_errors(self):
        for pair in ("bad..key=lib.xdl", "std.bits=bad.xdl", "x=lib.sv"):
            with self.assertRaises(ProjectError):
                bindings([self.map], [pair])
        for table in ('[libraries]\n"bad=k"="x.xdl"', '[libraries]\na.b="b.xdl"',
                      '[libraries]\nx="/not-relative.xdl"', '[other]'):
            self.map.write_text(table)
            with self.assertRaises(ProjectError):
                bindings([self.map], [])

    @unittest.skipUnless(XDL.is_file(), "build the release compiler")
    def test_same_declaration_scope_and_private_members(self):
        with self.selected("std.bits") as s:
            self.assertEqual(set(s.groups), {"std.bits"})
            self.assertEqual(set(s.public), {"std.bits.Cell"})
            self.assertEqual(set(s.libraries), {"std.bits", "other.bits"})
            self.assertEqual(s.signature("std.bits.Cell", ["W=5"])["signature"]["outputs"]["q"]["width"], 5)
            for member in ("std.bits.Helper", "other.bits.Cell", "std.bits.Fake"):
                with self.assertRaisesRegex(ProjectError, "not a public export"):
                    s.signature(member)
            with self.assertRaisesRegex(ProjectError, "E_CONSTRAINT"):
                s.signature("std.bits.Cell", ["W=9"])
        with self.selected("other.bits", "std.bits") as s:
            for key, width in (("other.bits", 7), ("std.bits", 4)):
                sig = s.signature(key+".Cell")["signature"]
                self.assertEqual(sig["parameters"], {"W": width})
                self.assertEqual(sig["module"], key.replace(".", "$")+"$$Cell")

    @unittest.skipUnless(XDL.is_file(), "build the release compiler")
    def test_read_only_check_detects_changes_and_missing_private_dependency(self):
        with self.assertRaisesRegex(ProjectError, "changed during"):
            with self.selected("std.bits"):
                self.helper.write_bytes(self.helper.read_bytes()+b"\n")
        self.helper.unlink()
        with self.assertRaises(ProjectError):
            with self.selected("std.bits"):
                self.fail("missing private member")

    @unittest.skipUnless(XDL.is_file(), "build the release compiler")
    def test_list_never_claims_the_body_is_valid(self):
        self.impl.write_text("module Cell(???")
        with self.selected("std.bits") as s:
            self.assertIn("std.bits.Cell", s.public)
            with self.assertRaisesRegex(ProjectError, "E_SYNTAX"):
                s.signature("std.bits.Cell")
