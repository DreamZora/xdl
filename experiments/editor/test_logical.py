"""Exercise logical library bindings through the public editor commands."""

import os
from pathlib import Path
import subprocess
import unittest

from xumi_tools.editor.syntax import format_text, symbols
from . import COMPILER, EDITOR
from .test_server import LspClient, span


class LogicalNames(unittest.TestCase):
    def test_reserved_key_segment_is_not_a_declaration(self):
        source = ("import module as M\nimport common.module.util\n"
                  "import fields.out as O\nimport std.bits as B\n"
                  "module Top(in as:bit,out q:bit){drive q=as}")
        names = symbols("file:///Top.xum", source)
        self.assertEqual([s["name"] for s in names], ["M", "util", "O", "B", "Top", "as", "q"])

    def test_format_and_symbols(self):
        source = ('import   common . math\nimport Trial\n'
                  'import core . // import ignored as hidden\n io   as  Pins\n'
                  'import Old from "../lib 目录//old.xum"\n'
                  'module Top(in as:bit,out q:bit){\ninst u=math . Buffer(d=as)\ndrive q=u.q\n}')
        expected = ('import common.math\nimport Trial\n'
                    'import core. // import ignored as hidden\nio as Pins\n'
                    'import Old from "../lib 目录//old.xum"\n'
                    'module Top(in as: bit, out q: bit) {\n    inst u = math.Buffer(d = as)\n'
                    '    drive q = u.q\n}')
        self.assertEqual(format_text(source), expected)
        self.assertEqual(format_text(expected), expected)
        names = symbols("file:///Top.xum", source)
        self.assertEqual([s["name"] for s in names],
                         ["math", "Trial", "Pins", "Old", "Top", "as", "q", "u"])
        self.assertEqual([s["location"]["range"] for s in names[:4]],
                         [span(0, 18, 22), span(1, 7, 12), span(3, 10, 14), span(4, 7, 10)])


class LogicalWorkspace(LspClient):
    def setUp(self):
        super().setUp()
        app = self.root / "app"
        libs = self.root / "lib 目录"
        app.mkdir()
        libs.mkdir()
        self.top = app / "Top.xum"
        self.entry = libs / "math.xum"
        self.trial = libs / "other.xum"
        self.leaf = libs / "Leaf.xum"
        self.source = ("import common.math\nmodule Top(in d:bit,out q:bit){\n"
                       "inst u=math.Buffer(d=d)\ndrive q=u.q\n}\n")
        self.buffer = ("import Trial\nmodule Buffer(in d:bit,out q:bit){\n"
                       "inst v=Trial.Leaf(d=d)\ndrive q=v.q\n}\n")
        self.top.write_text(self.source)
        self.entry.write_text('library Arithmetic { export Buffer from "Buffer.xum" }')
        self.entry.with_name("Buffer.xum").write_text(self.buffer)
        self.trial.write_text('library Hardware { export Leaf from "Leaf.xum" }')
        self.leaf.write_text("module Leaf(in d:bit,out q:bit){\ndrive q=d\n}")
        self.mappings = ('[libraries]\n"common.math"="../lib 目录/math.xum"\n'
                         'Trial="../lib 目录/other.xum"\n')
        self.manifest = app / "xumi.toml"
        self.root_config = 'version=1\ntop="Top"\nsource="Top.xum"\n'
        self.manifest.write_text(self.root_config + self.mappings)

    def test_repeatable_cli_and_unsaved_alias(self):
        self.start("--library", f"common.math={os.path.relpath(self.entry)}",
                   "--library", f"Trial={self.trial}")
        a, b = self.top.as_uri(), self.leaf.as_uri()
        self.open(a, self.source)
        self.assertEqual(self.diagnostics(a, 1), [])
        updated = self.source.replace("common.math", "common . math as M").replace("math.Buffer", "M.Buffer")
        self.change(a, 2, {"text": updated})
        self.assertEqual(self.diagnostics(a, 2), [])
        doc = {"uri": a}
        result = self.request("textDocument/documentSymbol", textDocument=doc)
        self.assertEqual(result[0]["name"], "M")
        self.assertEqual(result[0]["location"]["range"], span(0, 24, 25))
        edit, = self.request("textDocument/formatting", textDocument=doc,
                             options={"tabSize": 4, "insertSpaces": True})
        self.assertTrue(edit["newText"].startswith("import common.math as M\n"))
        self.open(b, self.leaf.read_text().replace("q=d", "q=missing"))
        self.assertEqual(self.diagnostics(a, 2), [])
        error, = self.diagnostics(b, 1)
        self.assertEqual((error["code"], error["data"]["instance"]), ("E_NAME", "Top.u.v"))
        self.assertEqual(error["range"], span(1, 8, 15))
        self.change(b, 2, {"text": self.leaf.read_text()})
        self.assertEqual((self.diagnostics(a, 2), self.diagnostics(b, 2)), ([], []))
        self.shutdown()
        self.assertEqual(self.top.read_text(), self.source)

    def test_missing_key_cannot_discover_adjacent_file(self):
        self.start()
        (self.top.parent / "common").mkdir()
        (self.top.parent / "common/math.xum").write_text(self.entry.read_text())
        self.open(self.top.as_uri(), self.source)
        error, = self.diagnostics(self.top.as_uri(), 1)
        self.assertEqual(error["code"], "E_IMPORT")
        self.assertEqual(error["range"], span(0, 7, 18))
        self.shutdown()

    def test_duplicate_and_invalid_options(self):
        key = f"common.math={self.entry}"
        for args in (["--library", key, "--library", key],
                     ["--project", self.manifest, "--library", key],
                     ["--library", "bad..key=x.xum"],
                     ["--library", "key=x.txt"]):
            with self.subTest(args=args):
                proc = subprocess.run([*EDITOR, "lsp", "--compiler", COMPILER, *args],
                                      input=b"", capture_output=True, timeout=8)
                self.assertEqual((proc.returncode, proc.stdout), (2, b""))
                self.assertIn(b"E_LIBRARY", proc.stderr)
                self.assertNotIn(b"Traceback", proc.stderr)

    def test_manifest_new_member_in_memory_and_rollback(self):
        self.start("--project", self.manifest)
        a, entry = self.top.as_uri(), self.entry.as_uri()
        new = self.entry.with_name("Temp.xum")
        self.open(a, self.source)
        self.assertEqual(self.diagnostics(a, 1), [])
        self.open(entry, self.entry.read_text().replace("Buffer.xum", "Temp.xum"))
        self.assertEqual(self.diagnostics(a, 1), [])
        self.assertEqual(self.diagnostics(entry, 1)[0]["code"], "E_IO")
        self.open(new.as_uri(), self.buffer)
        for uri in (a, new.as_uri(), entry):
            self.assertEqual(self.diagnostics(uri, 1), [])
        self.close(new.as_uri())
        self.assertEqual((self.diagnostics(new.as_uri()), self.diagnostics(a, 1)), ([], []))
        self.assertEqual(self.diagnostics(entry, 1)[0]["code"], "E_IO")
        self.close(entry)
        self.assertEqual((self.diagnostics(entry), self.diagnostics(a, 1)), ([], []))
        self.shutdown()
        self.assertFalse(new.exists())

    def package(self, child_owns):
        package = self.root / "pkg"
        package.mkdir()
        self.manifest.write_text(self.root_config +
                                 '[dependencies]\nchild={path="../pkg/xumi.toml",version="1.0.0"}\n'
                                 + ("" if child_owns else self.mappings))
        (package / "xumi.toml").write_text('version=1\ntop="Child"\nsource="Child.xum"\n'
                                         '[package]\nname="child"\nversion="1.0.0"\n'
                                         + (self.mappings if child_owns else ""))
        source = "module Top(in d:bit,out q:bit){inst u=Child(d=d) drive q=u.q}"
        self.top.write_text(source)
        child = package / "Child.xum"
        child.write_text(self.source.replace("Top", "Child") if child_owns else
                         "module Child(in d:bit,out q:bit){drive q=d}")
        return child

    def test_parent_may_not_use_child_keys(self):
        self.package(child_owns=True)
        self.start("--project", self.manifest)
        uri = self.top.as_uri()
        self.open(uri, self.top.read_text())
        self.assertEqual(self.diagnostics(uri, 1), [])
        self.change(uri, 2, {"text": self.source})
        issue, = self.diagnostics(uri, 2)
        self.assertEqual(issue["code"], "E_IMPORT")
        self.assertIn(str(self.manifest), issue["message"])
        self.change(uri, 3, {"text": self.top.read_text()})
        self.assertEqual(self.diagnostics(uri, 3), [])
        self.shutdown()

    def test_child_may_not_use_parent_keys(self):
        child = self.package(child_owns=False)
        self.start("--project", self.manifest)
        uri = child.as_uri()
        self.open(uri, self.source.replace("Top", "Child"))
        issue, = self.diagnostics(uri, 1)
        self.assertEqual(issue["code"], "E_IMPORT")
        self.assertIn(str(child.with_name("xumi.toml")), issue["message"])
        self.change(uri, 2, {"text": child.read_text()})
        self.assertEqual(self.diagnostics(uri, 2), [])
        self.shutdown()

    def test_pipeadd_shared_logical_dependency(self):
        root = Path("experiments/logical_project/workspace").resolve()
        self.start("--project", root / "xumi.toml")
        leaf = root / "normal/Add.xum"
        uri = leaf.as_uri()
        self.open(uri, leaf.read_text().replace("a +& b", "a +& missing"))
        issue, = self.diagnostics(uri, 1)
        self.assertEqual(issue["code"], "E_NAME")
        self.assertEqual(issue["data"]["instance"], "PipeAdd.narrow.op.add.cell")
        self.assertEqual(issue["range"], span(1, 22, 29))
        self.assertEqual(issue["relatedInformation"][0]["location"]["uri"],
                         (root / "lib/Leaf.xum").as_uri())
        self.change(uri, 2, {"text": leaf.read_text()})
        self.assertEqual(self.diagnostics(uri, 2), [])
        self.shutdown()

    def test_reserved_segment_and_cycle_recovery(self):
        self.start("--library", f"module={self.entry}", "--library", f"Trial={self.trial}")
        top = self.source.replace("common.math", "module as M").replace("math.Buffer", "M.Buffer")
        uri, leaf = self.top.as_uri(), self.leaf.as_uri()
        self.open(uri, top)
        self.assertEqual(self.diagnostics(uri, 1), [])
        self.open(leaf, "import module as M\n" + self.leaf.read_text())
        notices = [self.receive()["params"] for _ in range(3)]
        errors = [(n["uri"], d["code"]) for n in notices for d in n["diagnostics"]]
        buffer = self.entry.with_name("Buffer.xum").as_uri()
        self.assertEqual(errors, [(buffer, "E_CYCLE")])
        self.change(leaf, 2, {"text": self.leaf.read_text()})
        self.assertEqual((self.diagnostics(uri, 1), self.diagnostics(buffer), self.diagnostics(leaf, 2)),
                         ([], [], []))
        self.shutdown()

    def test_distinct_keys_with_same_declared_names(self):
        other = self.root / "other"
        other.mkdir()
        (other / "math.xum").write_text(self.entry.read_text())
        buf = other / "Buffer.xum"
        buf.write_text("module Buffer(in d:bit,out q:bit){drive q=d}")
        self.start("--library", f"common.math={self.entry}",
                   "--library", f"other.math={other / 'math.xum'}",
                   "--library", f"Trial={self.trial}")
        uri = self.top.as_uri()
        text = ("import common.math as A\nimport other.math as B\n"
                "module Top(in d:bit,out q:bit){inst u=A.Buffer(d=d) inst v=B.Buffer(d=u.q) drive q=v.q}")
        self.open(uri, text)
        self.assertEqual(self.diagnostics(uri, 1), [])
        self.open(buf.as_uri(), buf.read_text().replace("q=d", "q=missing"))
        self.assertEqual(self.diagnostics(uri, 1), [])
        issue, = self.diagnostics(buf.as_uri(), 1)
        self.assertEqual((issue["code"], issue["data"]["instance"]), ("E_NAME", "Top.v"))
        self.close(buf.as_uri())
        self.assertEqual((self.diagnostics(buf.as_uri()), self.diagnostics(uri, 1)), ([], []))
        self.change(uri, 2, {"text": text.replace(" as B", " as A")})
        self.assertEqual(self.diagnostics(uri, 2)[0]["code"], "E_IMPORT")
        self.shutdown()
