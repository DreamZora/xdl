"""Exercise two same-named libraries, a private helper and a transitive logical edge."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.catalog import bindings, select
from .evidence import CATALOG
from xdl_tools.project import ProjectError, build, digest

XDL = Path(os.getenv("XDL_COMPILER", "target/release/xdl"))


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
                      '[libraries]\nx="/not-relative.xdl"', '[other]',
                      '[libraries]\na="a.xdl"\n[samples]\n"other.cell"={T="bit"}',
                      '[libraries]\na="a.xdl"\n[samples]\n"a.cell"={}'):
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

    def cli(self, *args, failure=False):
        result = subprocess.run([sys.executable, "-m", "xdl_tools", "catalog", *args, "--compiler", XDL],
                                capture_output=True, text=True, timeout=20)
        if failure:
            self.assertEqual((result.returncode, result.stdout), (1, ""), result)
            return json.loads(result.stderr)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result)
        return result.stdout

    @unittest.skipUnless(XDL.is_file(), "build the release compiler")
    def test_selection_runs_both_the_compiler_and_project_on_user_sources(self):
        command = ("select", "std.bits", "--catalog", self.map)
        flags = json.loads(self.cli(*command, "--json"))
        self.assertEqual(flags, shlex.split(self.cli(*command)))
        self.assertEqual([item.partition("=")[0] for item in flags[1::2]], ["other.bits", "std.bits"])
        base = self.root.parent/"application"
        base.mkdir()
        source = base/"User.xdl"
        source.write_text('''import std.bits as B
        module User(in x:uint[4], out y:uint[4]){
          inst op=B.Cell(d=x)
          drive y=op.q
        }''')
        trace = base/"vectors.jsonl"
        trace.write_text("".join(json.dumps(dict(inputs=dict(x=x), expect=dict(y=(x+1)%16)))+"\n"
                                 for x in range(16)))
        actual = subprocess.check_output([XDL, source, *flags, "--sim", trace], timeout=20)
        self.assertEqual(json.loads(actual.splitlines()[-1])["checked"], 16)
        manifest = base/"xdl.toml"
        manifest.write_text('version=1\ntop="User"\nsource="User.xdl"\n[tests]\nadd="vectors.jsonl"\n'
                            +self.cli(*command, "--toml", base))
        result = build(manifest, XDL, write_lock=True)
        self.assertEqual(result.report["units"]["@root"]["traces"]["add"]["checked"], 16)
        before = {p: digest(p) for p in self.root.parent.rglob("*") if p.is_file()}
        checked = self.cli("check", "--catalog", self.map, "std.bits", "--json")
        self.assertEqual(set(json.loads(checked)["checked"]), {"std.bits.Cell"})
        self.assertEqual(result.artifacts, build(manifest, XDL, locked=True).artifacts)
        self.assertEqual(before, {p: digest(p) for p in self.root.parent.rglob("*") if p.is_file()})

    @unittest.skipUnless(XDL.is_file(), "build the release compiler")
    def test_library_name_is_distinct_from_compile_time_bits(self):
        flags = json.loads(self.cli("select", "--std", "std.bits", "--json"))
        source = self.root / "User.xdl"
        for alias in ("bits", "bit_ops"):
            key = "std.bits" if alias == "bits" else "std.bits as bit_ops"
            source.write_text(f"""import {key}
module User(in x:uint[8],out q:uint[8]) {{
    inst op={alias}.mask_merge[W=$bits(255)](prior=0,replacement=x,mask=255)
    drive q=op.merged
}}
""")
            result = subprocess.check_output([XDL, source, *flags, "--sim", "-"],
                                             input=b'{"inputs":{"x":247},"expect":{"q":247}}\n', timeout=10)
            self.assertEqual(json.loads(result.splitlines()[-1])["checked"], 1)

    @unittest.skipUnless(XDL.is_file(), "build the release compiler")
    def test_shipped_components_require_no_experimental_catalog(self):
        result = json.loads(self.cli("check", "--std", "--json"))
        stream = ("arbitrate", "broadcast", "crossing", "cut", "fifo", "gather", "group_arbiter",
                  "join_many", "merge", "pipeline", "ram_fifo", "reorder", "repack", "route",
                  "scatter", "slot")
        typed = {"std.stream." + name for name in stream}
        self.assertEqual(result["samples"], {member: {"T": "uint[8]"} for member in typed})
        self.assertEqual(set(result["checked"]), typed | {
            "std.flow.stored", "std.numeric.extend", "std.numeric.narrow",
            "std.bits.mask_merge", "std.bits.select_range",
            "std.numeric.round_even", "std.numeric.sat_add", "std.numeric.sum_tree", "std.queues.delay",
            "std.coding.mux", "std.coding.one_hot_decode",
            "std.coding.binary_to_gray", "std.coding.gray_to_binary", "std.flow.broadcast",
            "std.flow.join", "std.flow.merge", "std.memory.multi_read",
            "std.numeric.magnitude", "std.coding.pop_count", "std.coding.priority_encoder",
            "std.flow.skid", "std.flow.cut_ready", "std.queues.fifo", "std.queues.sync_fifo"})
        for private in ("fifo_pair", "fifo_ring"):
            err = self.cli("show", "--std", "std.queues."+private, failure=True)
            self.assertEqual(err["code"], "E_VISIBILITY")
        groups = json.loads(self.cli("list", "--std", "--json"))
        snake_case = r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$"
        for key, group in groups.items():
            for part in (*key.split("."), group["name"], *group["exports"]):
                self.assertRegex(part, snake_case)
            index = Path("stdlib").joinpath(*key.split(".")).with_suffix(".xdl")
            self.assertEqual(Path(group["source"]), index.resolve())
            for name, export in group["exports"].items():
                directory = index.with_suffix("") if key == "std.stream" else index.parent
                path = directory / (name + ".xdl")
                self.assertEqual(Path(export["source"]), path.resolve())
                self.assertEqual(result["checked"][f"{key}.{name}"], digest(path))
        self.assertEqual(self.cli("show", "--std", "std.flow.XStored", failure=True)["code"],
                         "E_VISIBILITY")
        self.assertEqual(self.cli("show", "--std", "std.coding.index_valid", failure=True)["code"],
                         "E_VISIBILITY")
        for key in ("std.storage", "std.words"):
            self.assertEqual(self.cli("select", "--std", key, failure=True)["code"], "E_LIBRARY")

    @unittest.skipUnless(XDL.is_file(), "build the release compiler")
    def test_type_samples_belong_to_a_member_and_explicit_types_take_priority(self):
        self.impl.write_text("module Cell[A:type,B:type](in a:A,in b:B,out q:A){drive q=a}")
        source = self.map.read_text() + '[samples]\n"std.bits.Cell" = { A = "uint[8]", B = "bit" }\n'
        self.map.write_text(source)
        with self.selected("std.bits", "other.bits") as chosen:
            data = chosen.signature("std.bits.Cell", types=["A=sint[17]"])
            self.assertEqual(data["sample"], {"B": "bit"})
            self.assertEqual(data["signature"]["outputs"]["q"]["type"], "sint[17]")
            self.assertNotIn("sample", chosen.signature("other.bits.Cell"))
        cmd = ("show", "std.bits.Cell", "--catalog", self.map)
        self.assertIn("  sample A=uint[8], B=bit", self.cli(*cmd))
        self.assertIn("  type A=sint[17]", self.cli(*cmd, "--type", "A=sint[17]"))
        self.assertNotIn("sample", json.loads(self.cli(*cmd, "--json", "--type", "A=bit",
                                                        "--type", "B=uint[2]")))
        self.assertEqual(self.cli(*cmd, "--type", "A=uint[0]", failure=True)["code"], "E_SIGNATURE")
        self.assertEqual(self.cli(*cmd, "--type", "A=bit", "--type", "A=bit",
                                  failure=True)["code"], "E_CATALOG")
        for name in ("Helper", "Missing"):
            self.map.write_text(source + f'"std.bits.{name}" = {{ A = "uint[8]" }}\n')
            self.assertEqual(self.cli("check", "std.bits", "--catalog", self.map, failure=True)["code"],
                             "E_CATALOG")
            self.assertNotIn("samples", json.loads(self.cli("check", "other.bits", "--catalog", self.map,
                                                            "--json")))

    @unittest.skipUnless(XDL.is_file(), "build the release compiler")
    def test_reserved_segment_visibility_and_negative_cli_cases(self):
        out = self.cli("list", "std.module", "--library", f"std.module={self.top}",
                       "--library", f"other.bits={self.root/'other.xdl'}")
        self.assertIn("Cell", out)
        self.assertNotIn("Helper", out)
        self.assertNotIn("other.bits", out)
        for command, code in [
            (("list",), "E_CATALOG"),
            (("select", "--std", "absent"), "E_LIBRARY"),
            (("select", "--std", "std.flow", "std.flow"), "E_LIBRARY"),
            (("list", "--catalog", CATALOG, "--catalog", self.map), "E_LIBRARY"),
            (("show", "--catalog", self.map, "std.bits.Helper"), "E_VISIBILITY"),
            (("show", "--catalog", CATALOG, "std.coding.XPad64"), "E_VISIBILITY"),
            (("show", "--catalog", CATALOG, "std.coding.XPopCount", "-P", "W=65"), "E_SIGNATURE"),
        ]:
            failure = self.cli(*command, failure=True)
            self.assertEqual(failure["code"], code, failure)
        self.impl.write_text("module Cell(in x:bit){???}")
        failure = self.cli("check", "std.bits", "--catalog", self.map, failure=True)
        self.assertIn("E_SYNTAX", failure["message"])

    @unittest.skipUnless(XDL.is_file(), "build the release compiler")
    def test_direct_binding_and_explicit_image(self):
        self.top.write_text('library Table { export Rom from "rom.xdl" }')
        (self.root/"rom.xdl").write_bytes(Path("examples/storage/rom.xdl").read_bytes())
        command = ("show", "vendor.table.Rom", "--library", f"vendor.table={self.top}", "--json")
        self.assertIn("E_IMAGE", self.cli(*command, failure=True)["message"])
        data = json.loads(self.cli(*command, "--image", "CODE=examples/storage/rom.hex"))
        self.assertEqual(data["signature"]["outputs"]["q"]["type"], "uint[8]")

    @unittest.skipUnless(XDL.is_file(), "build the release compiler")
    def test_external_caller_cannot_import_private_helper(self):
        source = self.root/"Caller.xdl"
        source.write_text("""import std.bits as B
           module Caller(in d:uint[4], out q:uint[4]){
               inst u=B.Helper(d=d)
               drive q=u.q
           }""")
        flags = json.loads(self.cli("select", "std.bits", "--catalog", self.map, "--json"))
        result = subprocess.run([XDL, source, *flags, "--emit", "signature"],
                                capture_output=True, timeout=20)
        self.assertEqual((result.returncode, result.stdout), (1, b""))
        self.assertIn(b"E_VISIBILITY", result.stderr)
