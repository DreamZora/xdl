"""Exercise image handling with the real compiler and a persistent stdio client."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

from experiments.editor import COMPILER
from experiments.editor.test_server import LspClient, span

FIXTURE = Path(__file__).resolve().parent / "fixture"


class V1Images(unittest.TestCase):
    def test_only_sources_consume_overlays(self):
        source = Path("examples/storage/rom.xum").resolve()
        image = source.with_suffix(".hex")
        request = dict(version=1, top=str(source), images={"CODE": str(image)},
                       overlays={str(image): "not hex"})
        changed = {**request, "overlays": {str(source): source.read_text().replace("CODE", "NONE")}}
        proc = subprocess.run([COMPILER, "--session-v1"], timeout=10, capture_output=True,
                              input="".join(json.dumps(r) + "\n" for r in [request, changed]), text=True)
        first, second = map(json.loads, proc.stdout.splitlines())
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(first["ok"])
        self.assertEqual(second["diagnostic"]["code"], "E_IMAGE")
        self.assertEqual(second["diagnostic"]["primary"]["file"], str(source))


class ProjectImages(LspClient):
    def setUp(self):
        super().setUp()
        shutil.copytree(FIXTURE, self.root, dirs_exist_ok=True)
        self.top = self.root / "Pair.xum"
        self.child = self.root / "table/Table.xum"
        self.code = self.root / "code.hex"
        self.data = self.root / "table/data words.mem"
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.manifest = self.root / "xumi.toml"

    def launch(self, **options):
        with patch.dict(os.environ, TMPDIR=str(self.scratch)):
            self.start("--project", self.manifest, **options)

    def issue(self, path, version, code, where):
        item, = self.diagnostics(path.as_uri(), version)
        self.assertEqual((item["code"], item["range"]), (code, where))
        self.assertNotIn("xumi-buffer-", item["message"])
        self.assertEqual(list(self.scratch.iterdir()), [])
        return item

    def test_unsaved_sources_and_package_scope(self):
        self.launch()
        top, child = self.top.as_uri(), self.child.as_uri()
        self.open(top, self.top.read_text())
        self.assertEqual(self.diagnostics(top, 1), [])
        self.open(child, self.child.read_text().replace("DATA", "UNKNOWN"))
        self.assertEqual(self.diagnostics(top, 1), [])
        self.issue(self.child, 1, "E_IMAGE", span(2, 40, 47))
        # CODE also fits four bits. The content cannot expose a scope error.
        self.change(child, 2, {"text": self.child.read_text().replace("DATA", "CODE")})
        self.assertEqual(self.diagnostics(top, 1), [])
        self.issue(self.child, 2, "E_IMAGE", span(2, 40, 44))
        self.change(child, 3, {"text": self.child.read_text()})
        self.assertEqual((self.diagnostics(top, 1), self.diagnostics(child, 3)), ([], []))
        # A caller can use names exported by a dependency.
        self.change(top, 2, {"text": self.top.read_text().replace("CODE", "DATA")})
        self.assertEqual((self.diagnostics(top, 2), self.diagnostics(child, 3)), ([], []))
        self.shutdown()
        self.assertIn("init CODE", self.top.read_text())
        self.assertIn("init DATA", self.child.read_text())

    def test_sibling_binding_is_not_visible(self):
        peer = self.root / "peer"
        peer.mkdir()
        (peer / "xumi.toml").write_text(
            'version = 1\ntop = "Other"\nsource = "Other.xum"\n'
            '[package]\nname = "peer"\nversion = "1.0.0"\n'
            '[images]\nSHARED = "seed"\n')
        (peer / "Other.xum").write_text("module Other(in x: bit, out y: bit) { drive y = x }")
        (peer / "seed").write_text("1\n2\n3\n")
        with self.manifest.open("a") as manifest:
            manifest.write('peer = { path = "peer/xumi.toml", version = "1.0.0" }\n')
        self.launch()
        self.open(self.child.as_uri(), self.child.read_text().replace("DATA", "SHARED"))
        item = self.issue(self.child, 1, "E_IMAGE", span(2, 40, 46))
        self.assertIn(str(self.child.parent / "xumi.toml"), item["message"])
        self.shutdown()

    def test_replaced_image_cannot_hide_an_alias(self):
        self.launch()
        top, data = self.top.as_uri(), self.data.as_uri()
        self.open(top, self.top.read_text())
        self.assertEqual(self.diagnostics(top, 1), [])
        self.data.unlink()
        self.data.hardlink_to(self.code)
        self.open(data, "a\n3\nf\n")
        self.assertEqual(self.diagnostics(top, 1), [])
        item = self.issue(self.data, 1, "E_IMAGE", span(0, 0, 0))
        self.assertIn(str(self.code), item["message"])
        self.data.unlink()
        self.data.write_text("a\n3\nf\n")
        self.change(data, 2, {"text": self.data.read_text()})
        self.assertEqual((self.diagnostics(top, 1), self.diagnostics(data, 2)), ([], []))
        self.shutdown()

    def test_file_role_wins_over_source_suffix(self):
        manifest = self.child.parent / "xumi.toml"
        renamed = self.data.with_suffix(".xum")
        self.data.rename(renamed)
        manifest.write_text(manifest.read_text().replace(self.data.name, renamed.name))
        self.launch()
        self.open(renamed.as_uri(), "  a\n  3\n f\n")
        self.assertEqual(self.diagnostics(renamed.as_uri(), 1), [])
        self.assertEqual(self.request("textDocument/formatting", textDocument={"uri": renamed.as_uri()},
                                      options={"insertSpaces": True, "tabSize": 4}), [])
        self.change(renamed.as_uri(), 2, {"text": "a\n3\ng"})
        self.issue(renamed, 2, "E_IMAGE", span(2, 0, 1))
        self.shutdown()

    def test_r8_firmware_and_unsaved_import(self):
        from experiments.stage26cpu.workspace import materialize

        work = self.root / "r8"
        self.manifest = materialize(work, "handoff", False)
        with (work / "machine-handoff.toml").open("a") as machine:
            machine.write('\n[images]\nCODE = "code.hex"\nDATA = "data.hex"\n')
        rom = work / "lib/soc/mem/store/BootRom.xum"
        code = work / "code.hex"
        original = code.read_text()
        self.launch()
        self.open(rom.as_uri(), "// moved\n" + rom.read_text())
        self.assertEqual(self.diagnostics(rom.as_uri(), 1), [])
        self.open(code.as_uri(), "100000000" + original[original.index("\n"):])
        item = self.issue(code, 1, "E_IMAGE", span(0, 0, 9))
        self.assertEqual(item["data"]["instance"], "R8Top.machine.boot")
        self.assertEqual(item["relatedInformation"][0]["location"],
                         {"uri": rom.as_uri(), "range": span(19, 43, 47)})
        self.assertEqual(self.diagnostics(rom.as_uri(), 1), [])
        self.change(code.as_uri(), 2, {"text": original})
        self.assertEqual((self.diagnostics(code.as_uri(), 2), self.diagnostics(rom.as_uri(), 1)), ([], []))
        self.shutdown()
        self.assertEqual(code.read_text(), original)

    def test_live_image_ranges_and_related_init(self):
        self.launch()
        uri = self.data.as_uri()
        original = self.data.read_bytes()
        bad = "a\n3\n10\n"
        self.open(uri, bad)
        item = self.issue(self.data, 1, "E_IMAGE", span(2, 0, 2))
        self.assertEqual(item["data"]["instance"], "Pair.table")
        self.assertEqual(item["relatedInformation"][0]["location"],
                         {"uri": self.child.as_uri(), "range": span(2, 40, 44)})
        for version, (text, where) in enumerate([
            ("a\r\n  😀 // bad\r\nf", span(1, 2, 4)),
            ("a\n3", span(1, 1, 1)),
            ("a\n3\n", span(2, 0, 0)),
            ("a\n3\nf\n4", span(3, 0, 1)),
        ], 2):
            self.change(uri, version, {"text": text})
            self.issue(self.data, version, "E_IMAGE", where)
        self.change(uri, 6, {"text": "a\n3\nf\n"})
        self.assertEqual(self.diagnostics(uri, 6), [])
        self.change(uri, 7, {"range": span(2, 0, 1), "text": "10"})
        self.issue(self.data, 7, "E_IMAGE", span(2, 0, 2))
        self.assertEqual(self.request("textDocument/formatting", textDocument={"uri": uri},
                                      options={"insertSpaces": True, "tabSize": 4}), [])
        self.assertEqual(self.request("textDocument/documentSymbol", textDocument={"uri": uri}), [])
        self.shutdown()
        self.assertEqual(self.data.read_bytes(), original)

    def test_unsaved_init_and_image_close_restore_disk(self):
        self.data.write_text("a\n3\n10\n")
        self.launch()
        child, image = self.child.as_uri(), self.data.as_uri()
        self.open(child, "// added\n" + self.child.read_text())
        self.assertEqual(self.diagnostics(child, 1), [])
        item = self.issue(self.data, None, "E_IMAGE", span(2, 0, 2))
        self.assertEqual(item["relatedInformation"][0]["location"],
                         {"uri": child, "range": span(3, 40, 44)})
        self.open(image, "a\n3\nf\n")
        self.assertEqual((self.diagnostics(child, 1), self.diagnostics(image, 1)), ([], []))
        self.close(image)
        self.assertEqual((self.diagnostics(image), self.diagnostics(child, 1)), ([], []))
        self.assertEqual(self.issue(self.data, None, "E_IMAGE", span(2, 0, 2)), item)
        self.data.write_text("a\n3\nf\n")
        self.change(child, 2, {"text": self.child.read_text()})
        self.assertEqual((self.diagnostics(child, 2), self.diagnostics(image)), ([], []))
        self.shutdown()

    def test_disk_loss_and_unbound_data(self):
        self.launch()
        top = self.top.as_uri()
        self.open(top, self.top.read_text())
        self.assertEqual(self.diagnostics(top, 1), [])
        self.open((self.root / "not-bound.hex").as_uri(), "0")
        self.rejected()
        self.code.unlink()
        self.change(top, 2, {"text": self.top.read_text()})
        self.assertEqual(self.diagnostics(top, 2), [])
        self.issue(self.code, None, "E_IO", span(0, 0, 0))
        self.open(self.code.as_uri(), "01\n02\n03\n")
        self.assertEqual((self.diagnostics(top, 2), self.diagnostics(self.code.as_uri(), 1)), ([], []))
        self.shutdown()
        self.assertFalse(self.code.exists())

    def test_cleanup_on_compiler_failure(self):
        self.launch(compiler=self.root)
        self.open(self.data.as_uri(), self.data.read_text())
        self.issue(self.top, None, "E_EDITOR_CHECK", span(0, 0, 0))
        self.assertEqual(self.diagnostics(self.data.as_uri(), 1), [])
        self.shutdown()
