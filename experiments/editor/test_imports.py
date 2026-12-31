import json
import os
from pathlib import Path
import subprocess
import unittest

from tempfile import TemporaryDirectory

from ..import_project import import_fixture

from xumi_tools.editor.syntax import format_text, symbols
from . import COMPILER
from .test_format import strip_columns
from .test_server import LspClient, span


class ImportSyntax(unittest.TestCase):
    def test_paths_comments_and_symbols(self):
        text = ('library  Blocks{\r\nexport   Buffer from "../💡  a//} export P.xum" // " {\r\n'
                'private Leaf from "detail/Leaf.xum"\r\n}\r\n')
        expected = ('library Blocks {\r\n    export Buffer from "../💡  a//} export P.xum" // " {\r\n'
                    '    private Leaf from "detail/Leaf.xum"\r\n}\r\n')
        self.assertEqual(format_text(text), expected)
        self.assertEqual(format_text(expected), expected)
        entries = symbols("file:///lib.xum", text)
        self.assertEqual([(e["name"], e.get("containerName")) for e in entries],
                         [("Blocks", None), ("Buffer", "Blocks"), ("Leaf", "Blocks")])
        with self.assertRaisesRegex(ValueError, "quote"):
            format_text('import Blocks from "unterminated //')

    def test_qualification_and_contextual_keywords(self):
        text = ('import Blocks from "../lib 目录//blocks.xum"\n'
                'module Top(in private: bit, out export: bit) {\n'
                '    inst library = Blocks.Buffer(d = private)\n'
                '    let import = library.q\n'
                '    drive export = import\n}')
        self.assertEqual(format_text(text.replace("Blocks.Buffer", "Blocks . Buffer")), text)
        names = [entry["name"] for entry in symbols("file:///Top.xum", text)]
        self.assertEqual(names, ["Blocks", "Top", "private", "export", "library", "import"])


class CompileImports(unittest.TestCase):
    def test_roundtrip(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        top = import_fixture(Path(directory.name)) / "AudioMeter.xum"
        graph = json.loads(subprocess.check_output([COMPILER, top, "--emit", "sources"], timeout=10))
        paths = [row["path"] for row in graph["files"]]
        self.assertTrue({"trial.xum", "samples.xum", "alerts.xum"} <= {Path(p).name for p in paths})
        overlays = {}
        for path in paths:
            text = Path(path).read_text()
            formatted = format_text(text.replace(" = ", "  =  "))
            self.assertEqual(format_text(formatted), formatted)
            overlays[path] = formatted
        request = dict(version=1, top=str(top), emit=["ir", "sv", "v"], no_source_comments=True)

        # Cold builds ensure a stale cache cannot make the comparison pass.
        def run(req):
            result = subprocess.check_output([COMPILER, "--session-v1"], timeout=10,
                                             text=True, input=json.dumps(req) + "\n")
            answer = json.loads(result)
            self.assertTrue(answer["ok"])
            self.assertEqual(set(answer["artifacts"]), {"ir", "sv", "v"})
            return strip_columns(answer["artifacts"])
        self.assertEqual(run(request), run(dict(request, overlays=overlays)))


class ImportedDocuments(LspClient):
    def setUp(self):
        super().setUp()
        self.top = self.root / "app" / "Top.xum"
        self.lib = self.root / "lib 目录" / "blocks.xum"
        self.buffer = self.lib.with_name("Buffer.xum")
        self.leaf = self.lib.parent / "detail" / "Leaf.xum"
        self.sources = {
            self.top: ('import Blocks from "../lib 目录//blocks.xum"\n'
                       'module Top(in d:bit,out q:bit){\n'
                       'inst u=Blocks.Buffer(d=d)\ndrive q=u.q\n}\n'),
            self.lib: ('library Blocks {\n    export Buffer from "Buffer.xum"\n'
                       '    private Leaf from "detail/Leaf.xum"\n}\n'),
            self.buffer: ('module Buffer(in d:bit,out q:bit){\n'
                          'inst v=Leaf(d=d)\ndrive q=v.q\n}\n'),
            self.leaf: 'module Leaf(in d:bit,out q:bit){\ndrive q=d\n}\n',
        }
        for path, text in self.sources.items():
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(text)

    def test_unsaved_import_and_private_member(self):
        self.start()
        a, b = self.top.as_uri(), self.leaf.as_uri()
        self.open(a, self.sources[self.top])
        self.assertEqual(self.diagnostics(a, 1), [])
        self.open(b, self.sources[self.leaf].replace("q=d", "q=missing"))
        self.assertEqual(self.diagnostics(a, 1), [])
        diag, = self.diagnostics(b, 1)
        self.assertEqual((diag["code"], diag["range"]), ("E_NAME", span(1, 8, 15)))
        self.assertEqual(diag["data"]["instance"], "Top.u.v")
        self.change(b, 2, {"text": self.sources[self.leaf]})
        self.assertEqual((self.diagnostics(a, 1), self.diagnostics(b, 2)), ([], []))
        self.change(a, 2, {"text": self.sources[self.top].replace("Blocks.Buffer", "Blocks.Leaf")})
        self.assertEqual(self.diagnostics(a, 2)[0]["code"], "E_VISIBILITY")
        self.assertEqual(self.diagnostics(b, 2), [])
        self.change(a, 3, {"text": self.sources[self.top]})
        self.assertEqual((self.diagnostics(a, 3), self.diagnostics(b, 2)), ([], []))
        self.close(b)
        self.assertEqual((self.diagnostics(b), self.diagnostics(a, 3)), ([], []))
        self.shutdown()
        self.assertEqual({p: p.read_text() for p in self.root.rglob("*") if p.is_file()}, self.sources)

    def test_standalone_library_and_missing_path(self):
        self.start()
        uri = self.lib.as_uri()
        self.lib.unlink()
        self.open(uri, self.sources[self.lib])
        self.assertEqual(self.diagnostics(uri, 1), [])
        result = self.request("textDocument/documentSymbol", textDocument={"uri": uri})
        self.assertEqual([s["name"] for s in result], ["Blocks", "Buffer", "Leaf"])
        missing = self.sources[self.lib].replace("detail/Leaf", "💡/gone")
        self.change(uri, 2, {"text": missing})
        diag, = self.diagnostics(uri, 2)
        self.assertEqual((diag["code"], diag["range"]), ("E_IO", span(2, 22, 35)))
        self.change(uri, 3, {"text": self.sources[self.lib]})
        self.assertEqual(self.diagnostics(uri, 3), [])
        self.shutdown()
        self.assertFalse(self.lib.exists())
        self.assertEqual(set(self.lib.parent.glob("*.xum")), {self.buffer})

    def test_manifest_transitive_and_memory_only(self):
        # Transfer the Leaf definition into a second library. Its only user
        # imports it from another directory. Neither library is a --lib input.
        leaf_lib = self.leaf.with_name("bits.xum")
        leaf_lib.write_text('library Bits { export Leaf from "Leaf.xum" }\n')
        self.lib.write_text(self.sources[self.lib].replace('    private Leaf from "detail/Leaf.xum"\n', ''))
        self.buffer.write_text('import Bits from "detail/bits.xum"\n'
                               + self.sources[self.buffer].replace('v=Leaf', 'v=Bits.Leaf'))
        manifest = self.root / "xumi.toml"
        manifest.write_text('version=1\ntop="Top"\nsource="app/Top.xum"\n')
        self.start("--project", manifest)
        a, b = self.top.as_uri(), self.leaf.as_uri()
        self.open(a, self.sources[self.top])
        self.assertEqual(self.diagnostics(a, 1), [])
        self.leaf.unlink()
        self.open(b, self.sources[self.leaf].replace("q=d", "q=absent"))
        self.assertEqual(self.diagnostics(a, 1), [])
        self.assertEqual(self.diagnostics(b, 1)[0]["code"], "E_NAME")
        self.change(b, 2, {"text": self.sources[self.leaf]})
        self.assertEqual((self.diagnostics(a, 1), self.diagnostics(b, 2)), ([], []))
        self.close(b)
        self.assertEqual((self.diagnostics(b), self.diagnostics(a, 1)), ([], []))
        self.assertEqual(self.diagnostics(leaf_lib.as_uri())[0]["code"], "E_IO")
        self.shutdown()
        self.assertFalse(self.leaf.exists())

    def test_shared_member_keeps_both_callers(self):
        source = import_fixture(self.root)
        panel, audio, flags = [source / path for path in
                               ("AlarmPanel.xum", "AudioMeter.xum", "alerts/detail/Flags.xum")]
        self.start()
        for caller in (panel, audio):
            self.open(caller.as_uri(), caller.read_text())
            self.assertEqual(self.diagnostics(caller.as_uri(), 1), [])
        self.open(flags.as_uri(), flags.read_text().replace("= held", "= missing"))
        for caller in (panel, audio):
            self.assertEqual(self.diagnostics(caller.as_uri(), 1), [])
        errors = self.diagnostics(flags.as_uri(), 1)
        self.assertEqual([(item["code"], item["data"]["instance"], item["data"]["params"])
                          for item in errors], [("E_NAME", "AlarmPanel.supply.flags", {"W": 4}),
                                               ("E_NAME", "AudioMeter.meter.flags", {"W": 2})])
        self.close(panel.as_uri())
        self.assertEqual(self.diagnostics(panel.as_uri()), [])
        self.assertEqual(self.diagnostics(flags.as_uri(), 1), errors[1:])
        self.change(flags.as_uri(), 2, {"text": flags.read_text()})
        self.assertEqual((self.diagnostics(audio.as_uri(), 1), self.diagnostics(flags.as_uri(), 2)), ([], []))
        self.shutdown()

    def test_import_project_timing_overlay(self):
        root = import_fixture(self.root) / "AudioMeter.xum"
        manifest = self.root / "xumi.toml"
        timing = self.root / "board.xumt"
        timing.write_text("timing for AudioMeter { clock clk = 10ns }")
        manifest.write_text(f'version=1\ntop="AudioMeter"\nsource="{os.path.relpath(root, self.root)}"\n'
                            'timing=["board.xumt"]\n')
        self.start("--project", manifest)
        self.open(timing.as_uri(), timing.read_text().replace("clk", "absent"))
        issue, = self.diagnostics(timing.as_uri(), 1)
        self.assertEqual(issue["code"], "E_TIMING_TARGET")
        self.change(timing.as_uri(), 2, {"text": timing.read_text()})
        self.assertEqual(self.diagnostics(timing.as_uri(), 2), [])
        self.shutdown()
