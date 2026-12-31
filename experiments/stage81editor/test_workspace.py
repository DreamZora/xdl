"""F51: diagnose the same transitive user library as the compiler."""
import subprocess

from xumi_tools.project import build
from ..editor.test_server import COMPILER, LspClient, span
from . import CELL, INDEX, INNER, LEAF, MANIFEST, OTHER, PIN, ROOTS, TOP, prepare


class Roots(LspClient):
    def send(self, method, params=None, **extra):
        if method == "initialize":
            params = {"capabilities": {"workspace": {"workspaceEdit": {"documentChanges": True}},
                                       "textDocument": {"rename": {"prepareSupport": True}}}}
        super().send(method, params, **extra)

    def setUp(self):
        super().setUp()
        prepare(self.root)
        self.manifest = self.root / "xumi.toml"
        self.top = (self.root / "Top.xum").as_uri()
        self.leaf = (self.root / LEAF).as_uri()
        self.inner = (self.root / INNER).as_uri()
        self.other = (self.root / OTHER).as_uri()

    def test_transitive_overlay_and_conflict(self):
        subprocess.run([COMPILER, "Top.xum", "--library-root", ROOTS[0], "--library-root", ROOTS[1],
                        "--emit", "sv"], cwd=self.root, capture_output=True, check=True, timeout=10)
        self.start("--project", self.manifest)
        self.open(self.top, TOP)
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.open(self.leaf, CELL.replace("d ^ m", "d ^ missing"))
        self.assertEqual(self.diagnostics(self.top, 1), [])
        issue, = self.diagnostics(self.leaf, 1)
        self.assertEqual((issue["code"], issue["range"], issue["data"]["instance"]),
                         ("E_NAME", span(1, 18, 25), "Top.stage.unit"))
        related, = issue["relatedInformation"]
        self.assertEqual(related["location"], dict(uri=self.inner, range=span(2, 9, 13)))
        self.change(self.leaf, 2, dict(range=span(1, 18, 25), text="m"))
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.assertEqual(self.diagnostics(self.leaf, 2), [])
        self.open(self.other, INDEX)
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.assertEqual(self.diagnostics(self.other, 1), [])
        conflict, = self.diagnostics(self.inner)
        self.assertEqual((conflict["code"], conflict["range"]), ("E_LIBRARY", span(0, 7, 15)))
        self.assertEqual(self.diagnostics(self.leaf, 2), [])
        self.close(self.other)
        self.assertEqual(self.diagnostics(self.other), [])
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.assertEqual(self.diagnostics(self.inner), [])
        self.assertEqual(self.diagnostics(self.leaf, 2), [])
        self.shutdown()
        self.assertEqual((self.root / LEAF).read_text(), CELL)
        self.assertFalse((self.root / OTHER).exists())

    def test_exact_key_wins(self):
        (self.root / OTHER).write_text("malformed")
        self.manifest.write_text(MANIFEST + PIN)
        self.start("--project", self.manifest)
        self.open(self.top, TOP)
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.open(self.inner, (self.root / INNER).read_text())
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.assertEqual(self.diagnostics(self.inner, 1), [])
        where = self.request("textDocument/definition", textDocument=dict(uri=self.inner),
                             position=dict(line=2, character=19))
        self.assertEqual(where, dict(uri=self.leaf, range=span(0, 7, 10)))
        self.shutdown()

    def test_lock_blocks_rename_until_overlay_undone(self):
        build(self.manifest, COMPILER, write_lock=True)
        lock = self.manifest.with_suffix(".lock")
        original = lock.read_bytes()
        self.start("--project", self.manifest)
        self.open(self.top, TOP)
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.open(self.leaf, CELL.replace("^", "&"))
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.assertEqual(self.diagnostics(self.leaf, 1), [])
        params = dict(textDocument=dict(uri=self.top), position=dict(line=2, character=17))
        self.send("textDocument/prepareRename", params, id=7)
        error = self.receive()["error"]
        self.assertEqual(error["code"], -32602)
        self.assertIn("E_LOCK", error["message"])
        self.change(self.leaf, 2, dict(text=CELL))
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.assertEqual(self.diagnostics(self.leaf, 2), [])
        self.assertEqual(self.request("textDocument/prepareRename", **params)["placeholder"], "P")
        edit, = self.request("textDocument/rename", **params, newName="Blue")["documentChanges"]
        self.assertEqual(edit["textDocument"], dict(uri=self.top, version=1))
        self.assertEqual([change["newText"] for change in edit["edits"]], ["Blue", "Blue"])
        self.shutdown()
        self.assertEqual((lock.read_bytes(), (self.root / "Top.xum").read_text()), (original, TOP))
